// This file is a part of "Candle" application.

#include <QCoreApplication>
#include <cmath>

#include "../parser/gcodeviewparse.h"
#include "machinelimits.h"

namespace {

const double TOLERANCE = 0.005;     // mm
const double ROUNDING = 0.01;       // tenths of a mm

}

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

FitResult checkFit(QVector<LineSegment> &segments, const QVector<ArcExtreme> &arcExtremes,
    const QVector3D &workOffset, const MachineLimits &limits)
{
    FitResult result;
    if (!limits.ready()) return result;

    const QVector3D low = limits.min(), high = limits.max();
    double least[3], most[3];
    bool moves[3] = { false, false, false };

    // Returns whether that is past the end of X or Y
    const auto add = [&](int axis, float value, double offset) {
        const double place = double(value) + offset;
        if (!qIsFinite(place)) {
            result.unplaced = true;
            return false;
        }
        least[axis] = moves[axis] ? qMin(least[axis], place) : place;
        most[axis] = moves[axis] ? qMax(most[axis], place) : place;
        moves[axis] = true;
        return axis < 2 && (place < low[axis] - TOLERANCE || place > high[axis] + TOLERANCE);
    };

    // Each segment starts where the last one ended
    bool startOutside[2] = { false, false };
    for (LineSegment &segment : segments) {
        const QVector3D &end = segment.modelEnd();
        const int unknown = segment.unknownAxes();
        if (unknown & FitNotes::NoMove) {
            // To where the machine is already, or to a place that is among arcExtremes
            for (int axis = 0; axis < 2; axis++) if (unknown & 1 << axis) startOutside[axis] = false;
            segment.setIsOutside(false);
            continue;
        }
        bool outside = false;
        for (int axis = 0; axis < 3; axis++) {
            // An axis that was never given stays where it is
            const bool known = !(unknown & 1 << axis);
            const bool endOutside = known && add(axis, end[axis], workOffset[axis]);
            if (axis == 2) continue;
            outside = outside || endOutside || (known && startOutside[axis]);
            startOutside[axis] = endOutside;
        }
        segment.setIsOutside(outside);
        result.outside = result.outside || outside;
    }
    for (const ArcExtreme &extreme : arcExtremes) {
        if (!add(extreme.axis, extreme.value, extreme.machine ? 0 : workOffset[extreme.axis]) || extreme.segment < 0) continue;
        segments[extreme.segment].setIsOutside(true);
        result.outside = true;
    }

    if (result.unplaced) return result;

    double overrun = TOLERANCE, spare = qInf();
    result.fits = true;
    for (int axis = 0; axis < 3; axis++) {
        if (!moves[axis]) continue;
        result.checked = true;
        for (int side : { 1, -1 }) {
            const double room = side > 0 ? high[axis] - most[axis] : least[axis] - low[axis];
            if (-room > overrun) {
                overrun = -room;
                result.fits = false;
            } else if (!result.fits || axis == 2 || room >= spare) {
                continue;
            } else {
                spare = room;
            }
            result.axis = axis;
            result.side = side;
            result.amount = result.fits ? qMax(0.0, room) : -room;
        }
    }
    if (!result.checked) result.fits = false;
    return result;
}

QString fitText(const FitResult &result, const MachineLimits &limits)
{
    const auto tr = [](const char *text) { return QCoreApplication::translate("ShopView", text); };

    if (!limits.isHomed()) return tr("Home to see limits");
    if (!limits.sizeKnown()) return tr("Machine size unknown");
    if (result.unplaced) return tr("Fit not checked");
    if (!result.checked) return QString();
    if (result.axis < 0) return tr("Fits");

    // Never rounded to the good side, but for what the numbers themselves are rounded by
    const double tenths = result.amount * 10;
    const double amount = (result.fits ? floor(tenths + ROUNDING) : ceil(tenths - ROUNDING)) / 10;
    const QString side = QString("XYZ").at(result.axis) + (result.side > 0 ? QString("+") : QString(QChar(0x2212)));
    return (result.fits ? tr("Fits, %1 mm spare at %2") : tr("Goes %1 mm past %2"))
        .arg(QString::number(amount), side);
}
