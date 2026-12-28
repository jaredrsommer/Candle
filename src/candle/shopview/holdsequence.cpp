// This file is a part of "Candle" application.

#include "holdsequence.h"

HoldSequence::Action HoldSequence::pause(qint64 ms)
{
    if (m_phase != None) return Nothing;

    return begin(Pausing, SendHold, ms);
}

HoldSequence::Action HoldSequence::resume()
{
    // Grbl ignores a resume until the hold is complete
    if (m_phase != Paused) return Nothing;

    return finish(SendResume);
}

HoldSequence::Action HoldSequence::stop(Motion m, qint64 ms)
{
    if (m_phase == Stopping) return Nothing;

    switch (m) {
    case Idle:
    case HoldDone:
        return finish(ResetHeld);
    case Jogging:
        return begin(Stopping, SendJogCancel, ms);
    case Running:
    case HoldMoving: {
        const bool sent = m_phase == Pausing;
        begin(Stopping, SendHold, ms);
        m_answered = m == HoldMoving;
        return sent ? Nothing : SendHold;
    }
    default:
        // No hold while homing or in alarm
        return finish(ResetLost);
    }
}

HoldSequence::Action HoldSequence::status(Motion m, qint64 ms)
{
    switch (m_phase) {
    case Pausing:
        if (m == HoldDone) {
            m_phase = Paused;
        } else if (m == HoldMoving) {
            m_answered = true;
        } else if (m == Alarmed) {
            clear();
        } else if (m == Running || m == Idle) {
            // Until the hold shows, this is a report from before it
            if (m_answered) clear();
            else if (ms - m_start >= ANSWERTIME) return begin(Pausing, SendHold, ms);
        }
        return Nothing;
    case Paused:
        // Somebody else released the hold
        if (m != HoldDone && m != HoldMoving && m != Other) clear();
        return Nothing;
    case Stopping:
        return stopStatus(m, ms);
    default:
        return Nothing;
    }
}

HoldSequence::Action HoldSequence::stopStatus(Motion m, qint64 ms)
{
    Action action = Nothing;

    switch (m) {
    case HoldDone:
        return finish(ResetHeld);
    case HoldMoving:
        m_answered = true;
        break;
    case Jogging:
        // One cancel may not be enough: a jog line that waits for room in the
        // planner survives it
        m_jog = true;
        m_answered = true;
        action = SendJogCancel;
        break;
    case Idle:
        if (m_jog) return finish(Nothing);
        break;
    case Running:
        // Not a jog after all, or the hold was released
        if (m_jog || m_answered) action = SendHold;
        m_jog = false;
        break;
    default:
        return finish(ResetLost);
    }

    const Action late = tick(ms);
    return late != Nothing ? late : action;
}

HoldSequence::Action HoldSequence::tick(qint64 ms)
{
    if (m_phase == Stopping && ms - m_start >= (m_answered ? STOPTIME : ANSWERTIME))
        return finish(ResetLost);

    return Nothing;
}

void HoldSequence::clear()
{
    finish(Nothing);
}

HoldSequence::Action HoldSequence::begin(Phase phase, Action action, qint64 ms)
{
    m_phase = phase;
    m_jog = action == SendJogCancel;
    m_answered = false;
    m_start = ms;
    return action;
}

HoldSequence::Action HoldSequence::finish(Action action)
{
    m_phase = None;
    m_jog = false;
    m_answered = false;
    return action;
}
