// This file is a part of "Candle" application.

#ifndef SHOPCONTROLLER_H
#define SHOPCONTROLLER_H

#include <QElapsedTimer>
#include <QObject>
#include <QTimer>

#include "holdsequence.h"
#include "shopstate.h"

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
    void rawLine(const QString &line);          // every line, before frmMain handles it
    void resetSent();                           // a soft reset is on its way
    void connectionChanged();                   // connected or disconnected
    bool holdsSending() const { return m_hold.holdsSending(); }
    bool stopping() const { return m_hold.phase() == HoldSequence::Stopping; }
    bool waitsForIdle() const;                  // the last line does not end the job yet
    bool isAtRest() const;                      // but this "Idle" report does
    bool jobEnded() const;                      // while a message box was open
    bool jogStopped(const QVector4D &held);     // no jog until its buttons are released
    bool jogStopped() const { return m_jogStopped; }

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

private slots:
    void onTimer();
    void onSenderStateChanged(int state);
    void notify();

private:
    enum Request { NoRequest, HomeRequest, UnlockRequest };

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
    void endJob();
    void stopJogging();

    void forgetPosition();
    void forgetOffsets(bool restore);

    bool isConnected() const;
    bool isHoming() const;
    bool isJogPending() const;
    bool isMovePending() const;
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

    // Offsets that a reset clears
    QString m_coordinateSystem = "G54";
    QString m_restoreSystem;
    bool m_temporaryZero = false;
    QString m_notice;

    // Stop and reset
    bool m_stopped = false;
    bool m_jogStopped = false;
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
