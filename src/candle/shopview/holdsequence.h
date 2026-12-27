// This file is a part of "Candle" application.

#ifndef HOLDSEQUENCE_H
#define HOLDSEQUENCE_H

#include <QtGlobal>

// Decides what to send to stop or pause the machine without losing its
// position: feed hold first, reset only once the hold is complete. It sends
// nothing itself; every call answers with what has to be sent now.
//
// Times are milliseconds of any clock that never goes back.
class HoldSequence
{
public:
    enum Phase { None, Pausing, Paused, Stopping };

    enum Action {
        Nothing,
        SendHold,
        SendResume,
        SendJogCancel,
        ResetHeld,      // reset at rest: the position is kept
        ResetLost       // reset without knowing that: the position may be lost
    };

    // What the machine does, as far as Candle knows
    enum Motion { Idle, Running, Jogging, Homing, HoldMoving, HoldDone, Alarmed, Other };

    Action pause(qint64 ms);
    Action resume();
    Action stop(Motion m, qint64 ms);
    Action status(Motion m, qint64 ms);     // for every status report
    Action tick(qint64 ms);                 // regularly, for a silent controller
    void clear();

    Phase phase() const { return m_phase; }
    bool holdsSending() const { return m_phase != None; }

private:
    static const int ANSWERTIME = 2000;     // for the first sign of a hold
    static const int STOPTIME = 10000;      // for the machine to come to rest

    Action begin(Phase phase, Action action, qint64 ms);
    Action finish(Action action);
    Action stopStatus(Motion m, qint64 ms);

    Phase m_phase = None;
    bool m_jog = false;         // stopping a jog, by jog cancel
    bool m_answered = false;    // the controller reacted to what was sent
    qint64 m_start = 0;
};

#endif // HOLDSEQUENCE_H
