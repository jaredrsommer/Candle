// This file is a part of "Candle" application.

#ifndef FITNOTES_H
#define FITNOTES_H

#include <QString>
#include <QStringList>

// What a program does that says nothing about where it goes, or more than GcodeParser
// understands. Read along with GcodeParser, line by line, for checkFit(): a move that
// cannot be placed must not be taken for one that fits.
class FitNotes
{
public:
    enum Axis { X = 1, Y = 2, Z = 4, AllAxes = 7 };
    // Taken for granted by GcodeParser, as the program did not say so before it moved
    enum Assumption { Metric = 1, Absolute = 2, PlaneXY = 4 };

    // Before the parser handles the line
    void addLine(const QStringList &words);

    // Axes whose place after the last line is not known in work coordinates: not given
    // yet, moved in machine coordinates (G53, G28, G30), or left by a tool change
    int unknownAxes() const { return m_unknown; }

    // The first word that makes the rest impossible to judge
    QString unclear() const { return m_unclear; }
    int assumptions() const { return m_assumptions; }
    int systems() const { return m_systems; }           // bit 0 for G54, to bit 5 for G59
    bool changesTool() const { return m_changesTool; }
    bool cancelsToolOffset() const { return m_cancelsToolOffset; }

    // Whether a line of the start or tool change commands leaves everything as it was
    // that a program relies on
    static bool isHarmless(const QString &line, const QString &system);

private:
    void setUnclear(const QString &word) { if (m_unclear.isEmpty()) m_unclear = word; }

    int m_unknown = AllAxes;
    QString m_unclear;
    int m_assumptions = 0;
    int m_systems = 0;
    bool m_changesTool = false;
    bool m_cancelsToolOffset = false;

    // Modes, as far as the program told
    bool m_unitsTold = false, m_metric = true;
    bool m_distanceTold = false, m_absolute = true;
    bool m_planeTold = false, m_planeXY = true;
    int m_motion = -1;
    bool m_ended = false;
};

#endif // FITNOTES_H
