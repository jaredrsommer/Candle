// This file is a part of "Candle" application.

#ifndef SHOPCONTROLLER_H
#define SHOPCONTROLLER_H

#include <QElapsedTimer>
#include <QHash>
#include <QObject>
#include <QPointer>
#include <QSet>
#include <QTimer>
#include <QVector4D>

#include "holdsequence.h"
#include "shopstate.h"

class QAbstractButton;
class QKeyEvent;
class QScriptEngine;
class QWindow;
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

    // Hooks for frmMain
    void watchJogButtons();                     // once they exist
    void rawLine(const QString &line);          // every line, before frmMain handles it
    void resetSent();                           // a soft reset is on its way
    void connectionChanged();                   // connected or disconnected
    bool holdsSending() const { return m_hold.holdsSending(); }
    bool stopping() const { return m_hold.phase() == HoldSequence::Stopping; }
    bool waitsForIdle() const;                  // the last line does not end the job yet
    bool isAtRest() const;                      // but this "Idle" report does
    // Counts what ends everything under way: a stop, an alarm, a reset. Code that
    // lets events in before it sends compares it (always 0 in the classic view)
    int stops() const { return m_stops; }
    bool jobEnded() const { return jobEnded(m_stops); }
    bool jobEnded(int stops) const;             // since stops() was that

    // Hooks for jogging
    bool mayJog(const QVector4D &direction) const;      // asked right before a $J is sent
    bool ownsJog() const { return m_ownsJog; }
    int jogStops() const { return m_jogStops; }         // counts what ends a jog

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

signals:
    void changed(const ShopState &state);

protected:
    bool eventFilter(QObject *obj, QEvent *event) override;

private slots:
    void onTimer();
    void onSenderStateChanged(int state);
    void onFocusWindowChanged(QWindow *window);
    void notify();

private:
    enum Request { NoRequest, HomeRequest, UnlockRequest };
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
    void keepChosenSystem();
    void endJob();
    void cutOff();
    void ownJog();
    void disownJog();
    void keyChanged(const QKeyEvent *event);
    void jogButtonChanged(QAbstractButton *button, bool pressed);
    QVector4D heldDirection() const;
    void jogStep();
    void endJog();
    void releaseJogButtons();
    void continueEndingJog();
    void addNotice(const QString &text);

    void forgetPosition();
    void forgetOffsets(bool restore);

    bool isConnected() const;
    bool isHoming() const;
    bool isJogPending() const;
    bool isMovePending() const;
    bool isSpindleOff() const;
    bool isSettled() const;
    bool needsReset() const;
    HoldSequence::Motion motion() const;
    ShopState::Screen screen() const;

    frmMain *m_main;
    HoldSequence m_hold;
    QElapsedTimer m_clock;
    QTimer m_timer;
    bool m_active = false;

    // Position
    bool m_homed = false;
    bool m_unlocked = false;
    int m_alarm = 0;
    bool m_alarmNeedsReset = false;

    // Last status report, and what was answered since
    int m_deviceState = -1;
    qint64 m_statusTime = 0;
    qint64 m_queryTime = 0;
    bool m_justReset = false;                   // no report yet since a reset
    bool m_moveAnswered = false;
    bool m_jogAnswered = false;
    int m_idleReports = 0;                      // in a row, with nothing answered between
    Spindle m_spindle = SpindleUnknown;         // by what was answered and reported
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

    // Stop and reset
    bool m_stopped = false;
    int m_stops = 0;
    QHash<QObject*, QVector4D> m_jogDirections; // of the jog buttons
    QSet<QObject*> m_heldButtons;               // down now
    QSet<QObject*> m_jogButtons;                // and pressed since the last stop
    bool m_ownsJog = false;
    bool m_stepWaits = false;                   // pressed while a jog was ending
    bool m_jogEnding = false;
    int m_jogStops = 0;
    int m_mouseStops = 0;                       // m_jogStops at the last mouse press
    QHash<quint32, quint32> m_keyUps;           // when each key went up last
    bool m_byKey = false;                       // the last input was a key, not the mouse
    bool m_freshKey = false;                    // and it was not down already
    quint32 m_keyUp = 0;                        // when that one went up last
    qint64 m_focusTime;                         // when the window got the keyboard
    bool m_mayBeDown = false;                   // a key or mouse button whose button is up
    QObject *m_releasedButton = nullptr;        // the last one of m_jogButtons a key let go
    quint32 m_releasedTime = 0;
    QList<QPointer<QScriptEngine>> m_engines;
    QList<QPointer<QScriptEngine>> m_stoppedEngines;
    bool m_resetAfterJog = false;
    bool m_ownReset = false;
    bool m_held = false;
    bool m_settled = true;
    qint64 m_resetTime;
    qint64 m_readyTime;
    Request m_request = NoRequest;
    qint64 m_requestTime = 0;                   // when it had to reset first
};

#endif // SHOPCONTROLLER_H
