// This file is a part of "Candle" application.

#ifndef MACHINELIMITS_H
#define MACHINELIMITS_H

#include <QString>
#include <QVector>
#include <QVector3D>

class LineSegment;
struct ArcExtreme;

// Where the machine can go, in machine coordinates and millimetres. Grbl tells
// how long each axis is, but not on which side of zero: builds differ, so that
// is read from where the machine stands after homing.
class MachineLimits
{
public:
    void setTravel(const QVector3D &mm);        // $130-$132; any value <= 0 means unknown
    // referencePlus decides for an axis that is at exactly 0: true means -travel to 0
    void learnDirections(const QVector3D &homePos, const bool referencePlus[3]);
    void clearHomed() { m_homed = false; }
    bool isHomed() const { return m_homed; }

    bool sizeKnown() const;
    bool ready() const { return sizeKnown() && m_homed; }

    // Only if ready
    QVector3D min() const;
    QVector3D max() const;

    // How far a jog may go: CLEARANCE is kept to the end of travel. If not
    // ready, the wanted distance
    double jogDistance(int axis, int sign, double machinePos, double wanted) const;
    // The same distance for every axis of the direction
    double jogDistance(const QVector3D &direction, const QVector3D &machinePos, double wanted) const;

    static constexpr double CLEARANCE = 1;

private:
    QVector3D m_travel;
    bool m_below[3] = { true, true, true };     // travel is -travel to 0
    bool m_homed = false;
};

struct FitResult
{
    bool unplaced = false;      // a place is no number: nothing can be said
    bool checked = false;       // there is something that can be compared, and the limits are known
    bool fits = false;
    bool outside = false;       // some segments are set to be outside
    int axis = -1;              // the tightest side: of X and Y if it fits, else the worst of all.
    int side = 0;               // -1 or 1. No axis if it fits and only Z ever moves
    double amount = 0;          // mm: spare or overrun
};

// Whether a program stays within the travel with work zero at workOffset (machine, mm).
// Counts every move, rapids too, but only what is known in work coordinates (see FitNotes).
// Sets isOutside() of the segments that leave X or Y, and clears it for the others
FitResult checkFit(QVector<LineSegment> &segments, const QVector<ArcExtreme> &arcExtremes,
    const QVector3D &workOffset, const MachineLimits &limits);

// "Fits, 22.5 mm spare at X+". Nothing if there was nothing to check
QString fitText(const FitResult &result, const MachineLimits &limits);

#endif // MACHINELIMITS_H
