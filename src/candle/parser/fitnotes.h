// This file is a part of "Candle" application.

#ifndef FITNOTES_H
#define FITNOTES_H

#include <QString>
#include <QStringList>
#include <QVector>
#include <QVector3D>

// What a program does that says nothing about where it goes, or more than GcodeParser
// understands. Read along with GcodeParser, line by line, for checkFit(): a move that
// cannot be placed must not be taken for one that fits.
class FitNotes
{
public:
    enum Axis { X = 1, Y = 2, Z = 4, AllAxes = 7 };
    // More about a point of the parser, in the same number as its unknown axes
    enum Mark {
        NoMove = 8,         // the program does not go there: the parser adds a point for most lines
        ByRadius = 16,      // an arc given by R: the parser's centre may be missing
        FromUnknown = 32    // times the axes whose place was not known before
    };
    // Taken for granted by GcodeParser, as the program did not say so before it moved
    enum Assumption { Metric = 1, Absolute = 2, PlaneXY = 4 };

    // A place that a line with G53, G28 or G30 goes to, for one axis in mm
    struct Target
    {
        int axis;
        float value;
        bool machine;       // machine coordinates, else those of the work
        int command;        // the point of the parser that stands for it, or -1
    };

    // For every line, also an empty one, before the others. The parser gets words, but
    // it takes some comments for words and the other way round
    void startLine(const QString &line, const QStringList &words);
    // Before the parser handles the line. It is at place, in the units of the program, and
    // command is the number of its next point
    void addLine(const QVector3D &place, int command);
    // The parser made no point of the last line
    void withoutPoint(int command);

    // For the points of the last line: axes whose place is not known in work coordinates,
    // as they were not given yet, moved in machine coordinates (G53, G28, G30), or left by
    // a tool change. And marks
    int unknownAxes() const { return m_unknown | m_marks; }
    const QVector<Target> &targets() const { return m_targets; }
    int moves() const { return m_moves; }               // lines that need a point

    // The first word that makes the rest impossible to judge, "(" for a comment and a null
    // character for one that cannot be shown, and where
    QString unclear() const { return m_unclear; }
    int unclearLine() const { return m_unclearLine; }
    int assumptions() const { return m_assumptions; }
    // The line that first selects a coordinate system, from 0 for G54 to 5 for G59, or 0
    int systemLine(int system) const { return m_systemLines[system]; }
    bool changesTool() const { return m_changesTool; }
    int toolOffsetLine() const { return m_toolOffsetLine; }         // that cancels it, or 0

    // Whether a line of the start or tool change commands leaves everything as it was
    // that a program relies on
    static bool isHarmless(const QString &line, const QString &system);

private:
    void setUnclear(const QString &word);

    int m_line = 0;                 // from 1
    QStringList m_words;            // of this line, as the controller reads it
    bool m_refused = false;         // the controller has nothing to do in this line, the parser may
    int m_unknown = AllAxes;
    int m_marks = 0;
    int m_moves = 0;
    QVector<Target> m_targets;
    QString m_unclear;
    int m_unclearLine = 0;
    int m_assumptions = 0;
    int m_systemLines[6] = { 0, 0, 0, 0, 0, 0 };
    bool m_changesTool = false;
    int m_toolOffsetLine = 0;

    // Modes, as far as the program told
    bool m_unitsTold = false, m_metric = true;
    bool m_distanceTold = false, m_absolute = true;
    bool m_planeTold = false;
    int m_plane = 170;              // ten times the G code
    int m_motion = -1;
    bool m_feed = false;            // there was one, and it is not 0
    bool m_ended = false;
};

#endif // FITNOTES_H
