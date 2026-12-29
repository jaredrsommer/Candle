// This file is a part of "Candle" application.

#ifndef SHOPCONTROLLER_H
#define SHOPCONTROLLER_H

#include <QElapsedTimer>
#include <QObject>
#include <QPointer>
#include <QTimer>

#include "holdsequence.h"
#include "machinelimits.h"
#include "shopquestions.h"
#include "shopstate.h"

class QAbstractButton;
class SliderBox;
class QScriptEngine;
class frmMain;

// The shop view's logic, without the view: stops, pauses, homes and starts,
// and knows whether the machine's position can be trusted. Accesses frmMain
// internals as a friend. frmMain keeps the connection and the sender and calls
// the hooks below.
//
// The actions do nothing unless the controller is active. Homed is tracked
// always, and a hold or stop that has begun is seen through in any case.
class ShopController : public QObject
{
    Q_OBJECT

public:
    explicit ShopController(frmMain *mainWindow);

    bool isActive() const { return m_active; }
    ShopState state() const;
    const MachineLimits &limits() const { return m_limits; }
    // Not from a change of a travel setting on, until the settings are read anew
    bool isSizeKnown() const { return m_limits.sizeKnown() && !isSizeChanging(); }

    // Hooks for frmMain
    void rawLine(const QString &line);          // every line, before frmMain handles it
    void resetSent();                           // a soft reset is on its way
    void connectionChanged();                   // connected or disconnected
    void settingsReceived();                    // the answer to $$ was stored
    void programLoading();                      // a file is being opened
    void programDropped();                      // opening it was aborted
    void programLoaded();
    // While a file is opened in the shop view nothing may start to move. It takes a while,
    // and Candle goes on with events. In the classic view these change nothing
    bool isOpeningFile() const { return m_active && isLoading(); }
    bool takesFile() const;
    bool takesCommand(const QString &command);  // a line that is about to be sent
    bool holdsSending() const { return m_hold.holdsSending(); }
    bool stopping() const { return m_hold.phase() == HoldSequence::Stopping; }
    void statusAsked();                         // "?" was sent
    // The refused line is not done with before that. If it is an M6, the tool change follows
    bool isAskingAboutError() const;
    bool waitsForIdle() const;                  // the last line does not end the job yet
    bool isAtRest() const;                      // but this "Idle" report does
    // Counts what ends everything under way: a stop, an alarm, a reset. Code that
    // lets events in before it sends compares it (always 0 in the classic view)
    int stops() const { return m_stops; }
    bool jobEnded() const { return jobEnded(m_stops); }
    bool jobEnded(int stops) const;             // since stops() was that

    // In place of message boxes, while the shop view is open. The first two wait for the
    // answer in an event loop, which a stop, an alarm, a reset and a lost connection end,
    // too. Closing the view ends it as well: ask again in the other one
    // The last one: go on without the line, but there is nothing to release
    enum ErrorChoice { SkipAndResume = 1, StopJob, ViewSwitched, SkipOnly };
    ErrorChoice askError(const QString &text);
    bool askToolCommands();
    void setErrors(const QString &text);        // more of them, while askError() waits
    void jobDone(const QTime &elapsed);
    // When each line of the program is done, in minutes from its start. Empty: not known
    void setLineTimes(const QVector<float> &times);
    void showMessage(const QString &title, const QString &text);
    // Candle has to see a job and a stop through. If it may not close, that is said
    bool mayClose();

    // Hooks for the classic jog buttons and keyboard control, which do nothing while
    // the shop view is open. If it was never open these change nothing
    bool mayJog() const { return !m_active && !m_jogEnding; }   // asked right before a $J is sent
    bool mayKeysJog() const { return !m_keysHeld; }
    int switches() const { return m_switches; }     // counts opening and closing: held buttons are up
    bool keepsKeyboardControl() const { return m_keyboardControl; }     // to be saved as on
    bool keyboardControlLoaded(bool on);            // returns whether to switch it on
    void keyboardControlTicked() { m_keyboardControl = false; }     // the user's choice counts again

    // Hooks for scripts
    void addScriptEngine(QScriptEngine *engine);
    bool isScriptStopped(QScriptEngine *engine) const;  // it was running at a stop
    bool takesRuntimeCommand(const QString &command) const;
    void runtimeCommandSent(const QString &command);

public slots:
    void setActive(bool active);
    void home();
    void unlock();
    void start();
    void pause();
    void resume();
    void stop();

    // A jog button of the view calls jogStart() when it is pushed and jogEnd() when it
    // is let go. The view must also call jogEnd() when that button is disabled or hidden;
    // it may be called at any time and as often as wanted. The controller itself does it
    // when the window is hidden, minimized, closed or loses the keyboard, and drops the
    // press at a stop, an alarm, a lost connection and when it is deactivated.
    //
    // Only the signs of the direction count. A step goes on after jogEnd(), a jog with
    // step 0 (Hold) ends with it. A press that comes while an earlier jog is still
    // ending waits for that, as long as it lasts.
    //
    // With no press held or waiting jogEnd() leaves a running goToXY0() and raiseZ()
    // alone. A new jogStart(), a stop, an alarm and deactivation end a goToXY0()
    void jogStart(QVector3D direction);
    void jogEnd();
    // Right after the jogEnd() of a button that was clicked. A step whose press came too soon
    // after the one before it is sent if the next report says that the machine stands
    void jogTapped();
    void setStep(double mm);                    // 0 = Hold; counts from the next press
    void setJogSpeed(int index);                // 0 slow, 1 medium, 2 fast; the same

    // Only with the machine at rest
    void zero(QString axes);                    // "X0 Y0": which axes are at 0 here
    void goToXY0();                             // raises Z first if it is low
    void raiseZ();

    // The answers to the questions, and the end of a message
    void skipError();
    void answerToolCommands(bool send);
    void closeMessage();

    // In percent of the programmed speed, up or down from what is set now
    void changeFeedOverride(int percent);
    void changeSpindleOverride(int percent);

signals:
    void changed(const ShopState &state);

protected:
    bool eventFilter(QObject *obj, QEvent *event) override;

private slots:
    void onTimer();
    void onSenderStateChanged(int state);
    void notify();

private:
    enum Request { NoRequest, HomeRequest, UnlockRequest };
    enum GoTo { NotGoing, Raising, Crossing };
    enum Spindle { SpindleOff, SpindleOn, SpindleUnknown };

    void statusLine(const QString &line);
    void answerLine(bool ok);
    void infoLine(const QString &line);
    void alarmLine(int code);
    void bannerLine();

    void apply(HoldSequence::Action action);
    void reset(bool positionLost);
    void ask(Request request);
    void sendRequest();
    void continueSending();
    void restoreCoordinateSystem();
    void askForSize();
    void keepChosenSystem();
    void endJob();
    void cutOff();
    void switchJogging();
    QList<QAbstractButton*> jogButtons() const;
    void releaseJogButtons();
    void endJog();
    void continueEndingJog();
    void addNotice(const QString &text);

    void startJog();
    void continueToZero();
    void dropJog();
    void endJogBeforeClosing();
    void removeQueuedJogs();
    void changeOverride(SliderBox *box, int percent);
    void sendJog(const QString &words, const QVector3D &direction, double feed);
    void findDirections();
    bool readVector(const QString &line, const QString &name, QVector3D &value) const;

    void forgetPosition();
    void forgetOffsets(bool restore);

    bool isConnected() const;
    bool isHoming() const;
    bool isJogPending() const;
    bool isSizeChanging() const;
    bool isJogUnderWay() const;
    bool isMovePending() const;
    bool isJogOver() const;
    bool isReadyToMove() const;
    bool isPlaceKnown() const;
    bool isZeroKnown() const;

    // Whether the program fits. What was found counts only for what it was found with
    struct FitBasis
    {
        int program = -1;
        QVector3D offset, low, high;
        QString system, commands;
        int wrongModes = 0;
        bool toolOffset = false;

        bool operator==(const FitBasis &other) const
        {
            return program == other.program && offset == other.offset && low == other.low && high == other.high
                && system == other.system && commands == other.commands && wrongModes == other.wrongModes
                && toolOffset == other.toolOffset;
        }
    };
    FitBasis fitBasis() const;
    bool isProgramReadable() const;
    bool isFitKnown() const;
    QString whyNotChecked() const;
    void updateFit();
    void readModes(const QString &words);
    bool isFree() const { return isReadyToMove() && !m_jogEnding && isJogOver() && isPlaceKnown(); }
    bool isStale(int share = 1) const;
    bool hasProgram() const;
    bool isLoading() const;
    bool isJogInTheWay() const;

    // The conditions of the actions
    bool mayHome() const;
    bool mayUnlock() const;
    bool mayStart() const;
    bool mayPause() const;
    bool mayResume() const;
    bool mayStop() const { return m_active && isConnected(); }
    bool mayStartJog() const { return m_active && !isStale() && !isLoading() && isReadyToMove(); }
    bool mayZero() const;
    bool mayGoToXY0() const { return mayStartJog() && isFree() && isZeroKnown() && isZeroInReach(); }
    bool mayRaiseZ() const { return mayStartJog() && isFree() && m_limits.ready() && isSizeKnown(); }
    bool mayOverride() const { return m_active && isConnected() && !isStale(); }
    bool mayOpen() const;
    bool maySkip() const;
    void released();
    bool isJustReleased() const;
    static const int TOOLCOMMANDS = -1;         // no line of the program
    bool isDoorOpen() const;
    bool isAtDoor() const;
    bool onlyReleases() const;
    bool isToolCommandPending() const;
    int waitingLine() const;
    int timeLeft(int line) const;
    void askForTimes();
    void announce();
    bool isAnnounced() const;
    QString waitingComment(int line) const;
    bool isChangingTool() const;
    ShopState::Panel panel() const;
    bool isZeroInReach() const;
    bool isSpindleOff() const;
    bool isSettled() const;
    bool needsReset() const;
    HoldSequence::Motion motion() const;
    ShopState::Screen screen() const;

    frmMain *m_main;
    HoldSequence m_hold;
    QElapsedTimer m_clock;
    qint64 m_holdTime = 0, m_tickTime = 0;     // of m_hold: without the time Candle was busy
    QTimer m_timer;
    bool m_active = false;

    // Position
    bool m_homed = false;
    bool m_unlocked = false;
    int m_alarm = 0;
    bool m_alarmNeedsReset = false;
    MachineLimits m_limits;
    bool m_sizeWanted = false;                  // these are old: the settings have to be read
    int m_oldAnswers = 0;                       // to $$, from before that, still to come
    bool m_directionsWanted = false;            // homed: the next report tells them
    QVector3D m_position;                       // machine, by the last report
    QVector3D m_workOffset;
    bool m_offsetKnown = false;                 // m_workOffset was reported since the last change
    int m_wrongModes = 0;                       // FitNotes::Assumption bits that are not so
    bool m_toolOffset = false;                  // G43.1

    FitResult m_fit;
    FitBasis m_fitBasis;
    QString m_notChecked;                       // instead of m_fit: why

    // Messages and questions
    ShopQuestions m_questions;
    QString m_errors;
    qint64 m_errorTime = 0;                     // when the hold for them was sent
    qint64 m_releaseTime = -1;                  // when "~" was sent last
    int m_announced = 0;                        // the line of the M0 that the panel names
    qint64 m_announceTime = 0;
    bool m_mayHoldAgain = false;                // a hold was sent since then, maybe before an M0
    bool m_lineRefused = false;                 // in this job: it goes on without that line
    QString m_messageTitle, m_messageText;

    // Last status report, and what was answered since
    int m_deviceState = -1;
    qint64 m_statusTime = 0;
    qint64 m_queryTime = 0;
    QList<qint64> m_queries;                    // when each "?" without an answer was sent
    qint64 m_answeredQuery = -1;                // the one the last report answers
    bool m_justReset = false;                   // no report yet since a reset
    bool m_moveAnswered = false;
    bool m_jogAnswered = false;
    bool m_placeChanged = false;                // by something else than a jog
    bool m_systemAnswered = false;
    int m_idleReports = 0;                      // in a row, with nothing answered between
    int m_silentTicks = 0;                      // of the timer, since a report was last due or came
    Spindle m_spindle = SpindleUnknown;         // by what was answered and reported
    bool m_spindleTurns = false;                // by the last report
    bool m_rawLines = false;                    // sent by a script past the sender

    // Offsets that a reset clears
    QString m_coordinateSystem = "G54";
    QString m_restoreSystem;
    bool m_restoreSent = false;
    bool m_temporaryZero = false;
    bool m_checkMode = false;
    QString m_uncheckedSystem;                  // from before check mode
    bool m_uncheckedZero = false;
    QString m_notice;
    bool m_dropped = false;                     // no file is open, as it was aborted

    // Stop and reset
    bool m_stopped = false;
    int m_stops = 0;
    QList<QPointer<QScriptEngine>> m_engines;
    QList<QPointer<QScriptEngine>> m_stoppedEngines;
    bool m_resetAfterJog = false;
    bool m_ownReset = false;
    bool m_held = false;
    bool m_settled = true;
    qint64 m_resetTime;
    qint64 m_readyTime;
    bool m_leftRunning = false;                 // when the connection was lost
    bool m_resetDue = false;                    // by frmMain, a second after it connected
    Request m_request = NoRequest;
    qint64 m_requestTime = 0;                   // when it had to reset first

    QVector<float> m_lineTimes;
    QVector<float> m_timeSettings;              // that these depend on
    qint64 m_timesAsked = 0;

    // Jogging
    double m_step = 1;
    int m_jogSpeed = 1;
    QVector3D m_jogDirection;                   // of the press that waits, with
    double m_jogStep = 0;                       // the step and
    double m_jogFeed = 0;                       // the speed there were then
    bool m_jogWaiting = false;                  // pressed, and nothing sent yet
    bool m_letGo = false;                       // while it waited
    bool m_tapped = false;                      // so it waits for one report, let go or not
    qint64 m_tapTime = 0;
    bool m_holding = false;                     // a Hold jog was sent and not let go
    int m_jogs = 0;                             // sent since the machine was at rest
    QVector3D m_jogTarget;                      // where these end
    GoTo m_goTo = NotGoing;                     // first Z goes up, then X and Y to 0
    double m_safeHeight = 0;
    bool m_jogLost = false;                     // was under way when the connection was lost

    // Classic jog buttons and keyboard control
    int m_switches = 0;
    bool m_jogEnding = false;                   // cancelled, but not over for all we know
    bool m_keysHeld = false;                    // since the shop view was closed, for all we know
    int m_quietTicks = 0;                       // of the timer, since a key event or a change of window
    bool m_opened = false;                      // ever
    bool m_keyboardControl = false;             // was on when the shop view switched it off
};

#endif // SHOPCONTROLLER_H
