// This file is a part of "Candle" application.

#ifndef FRAMEPACER_H
#define FRAMEPACER_H

#include <QtGlobal>

// Says when the next frame may be drawn. Frames are drawn in the thread that also answers
// clicks and the machine: after a slow one there is a rest of several times as long, up to a limit.
// Times are milliseconds of any one clock.
class FramePacer
{
public:
    void begin(qint64 ms) { m_begin = ms; m_drawing = true; }

    // On the screen. It may be shown again without being drawn, which does not count
    void end(qint64 ms)
    {
        if (!m_drawing) return;
        m_drawing = false;
        m_end = ms;
        m_time = ms - m_begin;
    }

    bool isDue(qint64 ms) const
    {
        return !(m_hurried && isSlow()) && (m_time == 0 || ms - m_end >= qMin<qint64>(RESTS * m_time, MAXREST));
    }

    bool isSlow() const { return m_time >= SLOWTIME; }

    // Something else must not wait for even one slow frame
    void setHurried(bool hurried) { m_hurried = hurried; }

private:
    static const int RESTS = 3;
    static const int SLOWTIME = 100;
    static const int MAXREST = 5000;    // or a single very long frame would freeze the picture

    qint64 m_begin = 0, m_end = 0, m_time = 0;
    bool m_drawing = false, m_hurried = false;
};

#endif // FRAMEPACER_H
