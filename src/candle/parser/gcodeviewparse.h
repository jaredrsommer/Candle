// This file is a part of "Candle" application.
// This file was originally ported from "GcodeViewParse.java" class
// of "Universal GcodeSender" application written by Will Winder
// (https://github.com/winder/Universal-G-Code-Sender)

// Copyright 2015-2025 Hayrullin Denis Ravilevich

#ifndef GCODEVIEWPARSE_H
#define GCODEVIEWPARSE_H

#include <QObject>
#include <QVector3D>
#include <QVector2D>
#include "linesegment.h"
#include "gcodeparser.h"
#include "../utils/util.h"

// A place that is not the end of a segment, for one axis: where an arc goes farthest, or
// a target of G53, G28 or G30
struct ArcExtreme
{
    ArcExtreme(int segment = -1, int axis = 0, float value = 0, bool machine = false)
        : segment(segment), axis(axis), value(value), machine(machine) {}

    int segment;        // -1 for what is not drawn, like an arc before Z was given: its end is here, too
    int axis;
    float value;
    bool machine;       // machine coordinates
};

class GcodeViewParse
{
public:
    enum RotationAxis {
        RotationAxisA,
        RotationAxisB,
        RotationAxisC
    };

    explicit GcodeViewParse();
    ~GcodeViewParse();

    QVector3D &getViewLowerBounds();
    QVector3D &getViewUpperBounds();

    QVector3D &getModelLowerBounds();
    QVector3D &getModelUpperBounds();

    double getModelMinLineLength() const;
    QSize getModelResolution() const;

    void setAxisRotationVector(RotationAxis axis, const QVector3D &vector);
    const QVector3D &getAxisRotationVector(RotationAxis axis);

    bool axisRotationUsed(RotationAxis axis);

    void updateFromParser(GcodeParser *gp, double arcPrecision, bool arcDegreeMode, std::function<bool()> isCancelled = nullptr);

    QVector<LineSegment> *getLineSegments();
    // Ownership transfer; rebuilds per-line index from segment line numbers
    void setLineSegments(QVector<LineSegment> *segments);

    // CSR index: segments for command line N are [lineSegmentRangeBegin(N), lineSegmentRangeEnd(N))
    int lineSegmentRangeBegin(int line) const;
    int lineSegmentRangeEnd(int line) const;
    bool hasLineSegments(int line) const;

    void reset();
    // Frees them, but the bounds stay: what is on the screen is still the old toolpath
    void releaseSegments();
    // All that updateFromParser() has made there, which gets what was here
    void take(GcodeViewParse &other);

    // For checkFit()
    const FitNotes &notes() const { return m_notes; }
    // How far arcs reach between the points they are drawn with, and the targets of notes()
    const QVector<ArcExtreme> &arcExtremes() const { return m_arcExtremes; }
    // Not a part of a program, from an aborted update, and every move has its place
    bool isComplete() const { return m_complete; }
    void setIncomplete() { m_complete = false; }
    // Another one whenever the segments are others
    int revision() const { return m_revision; }

private:
    bool absoluteMode;
    bool absoluteIJK;

    // Parsed object
    QVector3D m_viewLowerBounds;
    QVector3D m_viewUpperBounds;
    QVector3D m_modelLowerBounds;
    QVector3D m_modelUpperBounds;

    double m_modelMinLineLength;

    QVector<LineSegment> *m_lineSegments;
    QVector<int> *m_lineSegmentStarts;

    FitNotes m_notes;
    QVector<ArcExtreme> m_arcExtremes;
    bool m_complete = true;
    int m_revision = 0;

    // Parsing state.
    QVector3D lastPoint;
    int currentLine; // for assigning line numbers to segments.

    QMap<RotationAxis, QVector3D> m_axesRotationVectors;

    // Debug
    bool debug;
    // Whether it could be placed
    bool addArcExtremes(PointSegment *arc, const QVector3D &start, int firstSegment);
    void updateViewBounds(const QVector3D &point);
    void updateModelBounds(const QVector3D &point);

    void updateModelMinLineLength(const QVector3D &start, const QVector3D &end);
};

#endif // GCODEVIEWPARSE_H
