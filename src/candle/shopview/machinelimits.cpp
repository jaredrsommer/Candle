// This file is a part of "Candle" application.

#include "machinelimits.h"

void MachineLimits::setTravel(const QVector3D &mm)
{
    m_travel = mm;
}

void MachineLimits::learnDirections(const QVector3D &homePos, const bool referencePlus[3])
{
    for (int i = 0; i < 3; i++)
        m_below[i] = homePos[i] < 0 || (homePos[i] == 0 && referencePlus[i]);
    m_homed = true;
}

bool MachineLimits::sizeKnown() const
{
    return m_travel.x() > 0 && m_travel.y() > 0 && m_travel.z() > 0;
}

QVector3D MachineLimits::min() const
{
    QVector3D v;
    for (int i = 0; i < 3; i++) if (m_below[i]) v[i] = -m_travel[i];
    return v;
}

QVector3D MachineLimits::max() const
{
    QVector3D v;
    for (int i = 0; i < 3; i++) if (!m_below[i]) v[i] = m_travel[i];
    return v;
}

double MachineLimits::jogDistance(int axis, int sign, double machinePos, double wanted) const
{
    if (!ready()) return wanted;

    const double room = sign > 0 ? max()[axis] - CLEARANCE - machinePos
                                 : machinePos - min()[axis] - CLEARANCE;
    return qMax(0.0, qMin(wanted, room));
}

double MachineLimits::jogDistance(const QVector3D &direction, const QVector3D &machinePos, double wanted) const
{
    for (int i = 0; i < 3; i++)
        if (direction[i] != 0) wanted = jogDistance(i, direction[i] > 0 ? 1 : -1, machinePos[i], wanted);
    return wanted;
}
