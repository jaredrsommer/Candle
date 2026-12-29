// This file is a part of "Candle" application.
// This file was originally ported from "GcodeViewParse.java" class
// of "Universal GcodeSender" application written by Will Winder
// (https://github.com/winder/Universal-G-Code-Sender)

// Copyright 2015-2025 Hayrullin Denis Ravilevich

#include <QDebug>
#include <limits>
#include <QtConcurrent/QtConcurrent>
#include "gcodeviewparse.h"

GcodeViewParse::GcodeViewParse()
{
    absoluteMode = true;
    absoluteIJK = false;
    currentLine = 0;
    debug = true;

    m_lineSegments = new QVector<LineSegment>();
    m_lineSegmentStarts = new QVector<int>();

    setAxisRotationVector(RotationAxisA, Util::rotationVector(Util::RotationVectorX));
    setAxisRotationVector(RotationAxisB, Util::rotationVector(Util::RotationVectorX));
    setAxisRotationVector(RotationAxisC, Util::rotationVector(Util::RotationVectorX));

    m_viewLowerBounds = Util::nVector();
    m_viewUpperBounds = Util::nVector();

    m_modelLowerBounds = Util::nVector();
    m_modelUpperBounds = Util::nVector();

    m_modelMinLineLength = qQNaN();
}

GcodeViewParse::~GcodeViewParse()
{
    delete m_lineSegments;
    delete m_lineSegmentStarts;
}

QVector3D &GcodeViewParse::getViewLowerBounds()
{
    return m_viewLowerBounds;
}

QVector3D &GcodeViewParse::getViewUpperBounds()
{
    return m_viewUpperBounds;
}

QVector3D &GcodeViewParse::getModelLowerBounds() {
    return m_modelLowerBounds;
}

QVector3D &GcodeViewParse::getModelUpperBounds() {
    return m_modelUpperBounds;
}

void GcodeViewParse::updateViewBounds(const QVector3D &point)
{
    m_viewLowerBounds = Util::nMin(m_viewLowerBounds, point);
    m_viewUpperBounds = Util::nMax(m_viewUpperBounds, point);
}

void GcodeViewParse::updateModelBounds(const QVector3D &point)
{
    m_modelLowerBounds = Util::nMin(m_modelLowerBounds, point);
    m_modelUpperBounds = Util::nMax(m_modelUpperBounds, point);
}

void GcodeViewParse::updateModelMinLineLength(const QVector3D &start, const QVector3D &end)
{
    double length = (start - end).length();
    if (!qIsNaN(length) && length != 0) m_modelMinLineLength = qIsNaN(m_modelMinLineLength) ? length : qMin<double>(m_modelMinLineLength, length);
}

void GcodeViewParse::reset()
{
    delete m_lineSegments;
    delete m_lineSegmentStarts;

    m_lineSegments = new QVector<LineSegment>();
    m_lineSegmentStarts = new QVector<int>();

    currentLine = 0;

    m_notes = FitNotes();
    m_arcExtremes.clear();
    m_complete = true;
    m_revision++;

    m_viewLowerBounds = Util::nVector();
    m_viewUpperBounds = Util::nVector();
    
    m_modelLowerBounds = Util::nVector();
    m_modelUpperBounds = Util::nVector();
    
    m_modelMinLineLength = qQNaN();
}

void GcodeViewParse::releaseSegments()
{
    *m_lineSegments = QVector<LineSegment>();
    *m_lineSegmentStarts = QVector<int>();
    m_arcExtremes = QVector<ArcExtreme>();
    m_complete = false;
    m_revision++;
}

void GcodeViewParse::take(GcodeViewParse &other)
{
    qSwap(m_lineSegments, other.m_lineSegments);
    qSwap(m_lineSegmentStarts, other.m_lineSegmentStarts);
    qSwap(m_viewLowerBounds, other.m_viewLowerBounds);
    qSwap(m_viewUpperBounds, other.m_viewUpperBounds);
    qSwap(m_modelLowerBounds, other.m_modelLowerBounds);
    qSwap(m_modelUpperBounds, other.m_modelUpperBounds);
    qSwap(m_modelMinLineLength, other.m_modelMinLineLength);
    qSwap(m_notes, other.m_notes);
    qSwap(m_arcExtremes, other.m_arcExtremes);
    qSwap(m_complete, other.m_complete);
    m_revision++;
}

double GcodeViewParse::getModelMinLineLength() const
{
    return m_modelMinLineLength;
}

QSize GcodeViewParse::getModelResolution() const
{
    return QSize(((m_modelUpperBounds.x() - m_modelLowerBounds.x()) / m_modelMinLineLength) + 1,
                 ((m_modelUpperBounds.y() - m_modelLowerBounds.y()) / m_modelMinLineLength) + 1);
}

void GcodeViewParse::setAxisRotationVector(RotationAxis axis, const QVector3D &vector)
{
    m_axesRotationVectors[axis] = vector;
}

const QVector3D &GcodeViewParse::getAxisRotationVector(RotationAxis axis) {
    return m_axesRotationVectors[axis];
}

bool GcodeViewParse::axisRotationUsed(GcodeViewParse::RotationAxis axis)
{
    if (m_lineSegments->count() > 0) {
        switch (axis) {
            case RotationAxisA:
                if (!qIsNaN(m_lineSegments->constLast().axesEnd().x())){
                    return true;
                }
                break;
            case RotationAxisB:
                if (!qIsNaN(m_lineSegments->constLast().axesEnd().y())){
                    return true;
                }
                break;
            case RotationAxisC:
                if (!qIsNaN(m_lineSegments->constLast().axesEnd().z())){
                    return true;
                }
                break;
        }
    }
    return false;
}

// The straight pieces an arc is drawn with stay inside of it
bool GcodeViewParse::addArcExtremes(PointSegment *arc, const QVector3D &start, int firstSegment)
{
    const int count = m_lineSegments->count() - firstSegment;

    // From the first to the second axis is counterclockwise
    const int a = arc->plane() == PointSegment::XY ? 0 : arc->plane() == PointSegment::ZX ? 2 : 1;
    const int b = (a + 1) % 3;
    const QVector3D &end = *arc->point();
    const int unknown = arc->unknownAxes();
    double center[3] = { arc->center()->x(), arc->center()->y(), arc->center()->z() };

    if (unknown & FitNotes::ByRadius) {
        // The parser finds no centre for about every third half circle: by rounding they
        // are a little too long. As much as rounding can do is taken off here, so that
        // the arc reaches rather too far, by less than 0.05 mm, than not far enough
        const double wayA = double(end[a]) - start[a], wayB = double(end[b]) - start[b];
        const double chord = hypot(wayA, wayB), radius = arc->getRadius();
        const double largest = qMax(qMax(qAbs(start[a]), qAbs(start[b])), qMax(qAbs(end[a]), qAbs(end[b])));
        const double rounding = chord * (largest + chord) * std::numeric_limits<float>::epsilon();
        const double height = sqrt(qMax(0.0, radius * radius - chord * chord / 4 - rounding))
            * (arc->isClockwise() ? -1 : 1);
        center[a] = start[a] + wayA / 2 - height * wayB / chord;
        center[b] = start[b] + wayB / 2 + height * wayA / chord;
    }

    const double startA = start[a] - center[a], startB = start[b] - center[b];
    const double radius = hypot(startA, startB);
    const double from = atan2(startB, startA);
    double sweep = atan2(end[b] - center[b], end[a] - center[a]) - from;
    if (arc->isClockwise()) sweep = -sweep;

    const int last = count ? firstSegment + count - 1 : -1;
    for (int axis = 0; axis < 3; axis++)
        if (!(unknown & 1 << axis)) m_arcExtremes.append(ArcExtreme(last, axis, end[axis]));
    if (!qIsFinite(sweep) || !qIsFinite(radius)) return false;

    // Nothing is a full circle, and so is less than what Grbl takes for nothing
    const double full = 2 * M_PI, nothing = 5e-7;
    while (sweep <= nothing) sweep += full;
    while (sweep > full + nothing) sweep -= full;
    if (arc->getArcTurns() > 1) sweep = full;

    for (int quarter = 0; quarter < 4; quarter++) {
        double angle = quarter * M_PI / 2 - from;
        if (arc->isClockwise()) angle = -angle;
        while (angle < 0) angle += full;
        while (angle >= full) angle -= full;
        if (angle > sweep) continue;

        const int axis = quarter % 2 ? b : a;
        if (unknown & 1 << axis) continue;
        m_arcExtremes.append(ArcExtreme(count ? firstSegment + qMin(count - 1, int(angle / sweep * count)) : -1, axis,
            float(center[axis] + (quarter < 2 ? radius : -radius))));
    }
    return true;
}

void GcodeViewParse::updateFromParser(GcodeParser *gp, double arcPrecision, bool arcDegreeMode, std::function<bool()> isCancelled)
{
    QList<PointSegment*> *psl = gp->getPointSegmentList();
    // For a line segment list ALL arcs must be converted to lines.
    const double minArcLength = 0.1;
    const double rotationDelta = 5.0;

    QVector3D *start, *end;
    start = NULL;
    end = NULL;
    QVector3D *startAxes = NULL;
    QVector3D *endAxes = NULL;
    QMatrix4x4 startRotation;
    QMatrix4x4 endRotation;
    int index = 0;
    int lineIndex = 0;

    m_notes = gp->notes();
    m_arcExtremes.clear();
    m_revision++;
    int placed = 0, target = 0;

    // CSR line index: segments of command line N occupy [starts[N], starts[N + 1])
    int indexedLine = -1;
    auto beginLine = [this, &indexedLine](int line) {
        while (indexedLine < line) { m_lineSegmentStarts->append(m_lineSegments->count()); indexedLine++; }
    };
    auto finishStarts = [&]() {
        beginLine(qMax(0, psl->count() - 1));
        m_lineSegmentStarts->append(m_lineSegments->count());
    };

    foreach (const auto &segment, *psl) {
        PointSegment *ps = segment;
        bool isMetric = ps->isMetric();
        ps->convertToMetric();

        end = ps->point();
        endAxes = ps->axes();

        // start is null for the first iteration.
        if (start != NULL) {           
            const int segmentsBefore = m_lineSegments->count();
            const bool isMove = !(ps->unknownAxes() & FitNotes::NoMove);
            if (isMove && !ps->isArc()) placed++;

            // Expand arc for graphics.            
            if (ps->isArc()) {
                QList<QVector3D> points =
                    GcodePreprocessorUtils::generatePointsAlongArcBDring(
                        ps->plane(), *start, *end,
                        *ps->center(), ps->isClockwise(), ps->getRadius(),
                        minArcLength, arcPrecision, arcDegreeMode, ps->getArcTurns());

                // Create line segments from points.
                int segments = points.length();
                if (segments > 0) {
                    double rotation = (Util::nAssign(startAxes->x()) - Util::nAssign(endAxes->x()));
                    double segmentRotation = rotation / segments;

                    const int firstSegment = m_lineSegments->count();
                    QVector3D startPoint = *start;
                    foreach (QVector3D nextPoint, points) {
                        if (nextPoint == startPoint) continue;
                        if (!Util::nIsNaN(m_axesRotationVectors[RotationAxisA]))
                            endRotation.rotate(segmentRotation, m_axesRotationVectors[RotationAxisA]);

                        beginLine(ps->getLineNumber());

                        LineSegment ls(startRotation * startPoint,
                            endRotation * nextPoint, lineIndex);
                        ls.setIsArc(ps->isArc());
                        ls.setIsClockwise(ps->isClockwise());
                        ls.setPlane(ps->plane());
                        ls.setIsFastTraverse(ps->isFastTraverse());
                        ls.setIsZMovement(ps->isZMovement());
                        ls.setIsMetric(isMetric);
                        ls.setIsAbsolute(ps->isAbsolute());
                        ls.setIsInverseTimeFeed(ps->isInverseTimeFeed());
                        ls.setSpeed(ps->getSpeed());
                        ls.setSpindleSpeed(ps->getSpindleSpeed());
                        ls.setDwell(ps->getDwell());
                        // Nothing is known on the way from an unknown place. The end of the arc
                        // is among the extremes
                        ls.setUnknownAxes(ps->unknownAxes() | ps->unknownAxes() / FitNotes::FromUnknown);
                        ls.setModelStart(startPoint);
                        ls.setModelEnd(nextPoint);
                        ls.setAxesStart(*startAxes);
                        ls.setAxesEnd(*endAxes);
                        ls.setIndex(index++);

                        this->updateViewBounds(ls.getEnd());
                        this->updateModelBounds(nextPoint);

                        m_lineSegments->append(ls);

                        startPoint = nextPoint;
                        startRotation = endRotation;
                    }
                    if (isMove && addArcExtremes(ps, *start, firstSegment)) placed++;
                    lineIndex++;
                } else if (isMove && addArcExtremes(ps, *start, m_lineSegments->count())) {
                    placed++;
                }
            // Expand spline for graphics
            } else if (ps->isSpline()) {
                QList<QVector3D> points =
                    GcodePreprocessorUtils::generatePointsAlongSpline(
                        *start, *end,
                        ps->getSplineControlPoint1(),
                        ps->getSplineControlPoint2());

                // Create line segments from points
                int segments = points.length();
                if (segments > 0) {
                    double rotation = (Util::nAssign(startAxes->x()) - Util::nAssign(endAxes->x()));
                    double segmentRotation = rotation / segments;

                    QVector3D startPoint = *start;
                    foreach (QVector3D nextPoint, points) {
                        if (!Util::nIsNaN(m_axesRotationVectors[RotationAxisA]))
                            endRotation.rotate(segmentRotation, m_axesRotationVectors[RotationAxisA]);

                        beginLine(ps->getLineNumber());

                        LineSegment ls(startRotation * startPoint,
                            endRotation * nextPoint, lineIndex);
                        ls.setIsSpline(true);
                        ls.setIsFastTraverse(ps->isFastTraverse());
                        ls.setIsZMovement(ps->isZMovement());
                        ls.setIsMetric(isMetric);
                        ls.setIsAbsolute(ps->isAbsolute());
                        ls.setIsInverseTimeFeed(ps->isInverseTimeFeed());
                        ls.setSpeed(ps->getSpeed());
                        ls.setSpindleSpeed(ps->getSpindleSpeed());
                        ls.setDwell(ps->getDwell());
                        ls.setUnknownAxes(ps->unknownAxes());
                        ls.setModelStart(startPoint);
                        ls.setModelEnd(nextPoint);
                        ls.setAxesStart(*startAxes);
                        ls.setAxesEnd(*endAxes);
                        ls.setIndex(index++);

                        this->updateViewBounds(ls.getEnd());
                        this->updateModelBounds(nextPoint);

                        m_lineSegments->append(ls);

                        startPoint = nextPoint;
                        startRotation = endRotation;
                    }
                    lineIndex++;
                }
            // Line
            } else {
                QVector3D startPoint = *start;
                QVector3D nextPoint;
                double rotation = (Util::nAssign(startAxes->x()) - Util::nAssign(endAxes->x()));
                int segments = qMax<int>(qAbs(rotation) / rotationDelta, 1);
                QVector3D segmentVector = (*end - startPoint) / segments;
                double segmentRotation = rotation / segments;

                // Create line segments on axis rotation
                for (int i = 0; i < segments; i++)
                {
                    nextPoint = segments > 1 ? startPoint + segmentVector : *end;

                    if (!Util::nIsNaN(m_axesRotationVectors[RotationAxisA]))
                        endRotation.rotate(segmentRotation, m_axesRotationVectors[RotationAxisA]);

                    beginLine(ps->getLineNumber());

                    LineSegment ls(startRotation * startPoint, endRotation * nextPoint, lineIndex);

                    ls.setIsArc(ps->isArc());
                    ls.setIsFastTraverse(ps->isFastTraverse());
                    ls.setIsZMovement(ps->isZMovement());
                    ls.setIsMetric(isMetric);
                    ls.setIsAbsolute(ps->isAbsolute());
                    ls.setIsInverseTimeFeed(ps->isInverseTimeFeed());
                    ls.setSpeed(ps->getSpeed());
                    ls.setSpindleSpeed(ps->getSpindleSpeed());
                    ls.setDwell(ps->getDwell());
                    ls.setUnknownAxes(ps->unknownAxes());
                    ls.setModelStart(startPoint);
                    ls.setModelEnd(nextPoint);
                    ls.setAxesStart(*startAxes);
                    ls.setAxesEnd(*endAxes);
                    ls.setIndex(index);

                    this->updateViewBounds(ls.getEnd());
                    this->updateModelBounds(nextPoint);
                    this->updateModelMinLineLength(startPoint, nextPoint);

                    m_lineSegments->append(ls);

                    startPoint = nextPoint;
                    startRotation = endRotation;
                }

                lineIndex++;
                index++;
            }

            for (; target < m_notes.targets().count(); target++) {
                const FitNotes::Target &t = m_notes.targets().at(target);
                if (t.command > ps->getLineNumber()) break;
                const bool drawn = t.command == ps->getLineNumber() && m_lineSegments->count() > segmentsBefore;
                m_arcExtremes.append(ArcExtreme(drawn ? m_lineSegments->count() - 1 : -1, t.axis, t.value, t.machine));
            }
        }
        start = end;
        startAxes = endAxes;

        if (isCancelled && isCancelled()) {
            m_complete = false;
            finishStarts();
            return;
        }
    }

    // Those that no point stands for
    for (; target < m_notes.targets().count(); target++) {
        const FitNotes::Target &t = m_notes.targets().at(target);
        m_arcExtremes.append(ArcExtreme(-1, t.axis, t.value, t.machine));
    }
    if (placed != m_notes.moves()) m_complete = false;

    finishStarts();
}

QVector<LineSegment> *GcodeViewParse::getLineSegments()
{
    return m_lineSegments;
}

void GcodeViewParse::setLineSegments(QVector<LineSegment> *segments)
{
    delete m_lineSegments;
    m_lineSegments = segments;
    m_arcExtremes.clear();
    m_revision++;

    // Rebuild CSR starts from segment line numbers (non-decreasing)
    m_lineSegmentStarts->clear();
    int indexedLine = -1;
    int maxLine = 0;
    for (int i = 0; i < m_lineSegments->count(); i++) {
        int line = m_lineSegments->at(i).getLineNumber();
        maxLine = qMax(maxLine, line);
        while (indexedLine < line) { m_lineSegmentStarts->append(i); indexedLine++; }
    }
    while (indexedLine < maxLine) { m_lineSegmentStarts->append(m_lineSegments->count()); indexedLine++; }
    m_lineSegmentStarts->append(m_lineSegments->count());
}

int GcodeViewParse::lineSegmentRangeBegin(int line) const
{
    if (line < 0 || line + 1 >= m_lineSegmentStarts->count())
        return 0;
    return m_lineSegmentStarts->at(line);
}

int GcodeViewParse::lineSegmentRangeEnd(int line) const
{
    if (line < 0 || line + 1 >= m_lineSegmentStarts->count())
        return 0;
    return m_lineSegmentStarts->at(line + 1);
}

bool GcodeViewParse::hasLineSegments(int line) const
{
    return lineSegmentRangeEnd(line) > lineSegmentRangeBegin(line);
}
