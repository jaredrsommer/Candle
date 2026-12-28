// This file is a part of "Candle" application.

#ifndef MACHINELIMITS_H
#define MACHINELIMITS_H

#include <QVector3D>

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

#endif // MACHINELIMITS_H
