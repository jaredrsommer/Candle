// This file is a part of "Candle" application.
// Copyright 2015-2025 Hayrullin Denis Ravilevich

#ifndef GCODEDRAWER_H
#define GCODEDRAWER_H

#include <QObject>
#include <QVector3D>
#include "../parser/linesegment.h"
#include "../parser/gcodeviewparse.h"
#include "shaderdrawable.h"

class GcodeDrawer : public QObject, public ShaderDrawable
{
    Q_OBJECT
public:
    enum GrayscaleCode { S, Z };
    enum DrawMode { Vectors, Raster };

    explicit GcodeDrawer();

    void update();
    void update(QList<int> indexes);
    bool updateData();
    void drawPainter(QPainter &painter, const QMatrix4x4 &projection, double ratio) override;

    QVector3D getViewLowerBounds();
    QVector3D getViewUpperBounds();

    QVector3D getModelLowerBounds();
    QVector3D getModelUpperBounds();

    void setViewParser(GcodeViewParse* viewParser);
    GcodeViewParse* viewParser();        

    bool simplify() const;
    void setSimplify(bool simplify);

    double simplifyPrecision() const;
    void setSimplifyPrecision(double simplifyPrecision);

    // About how many lines are drawn at most, 0 for any number
    void setLineLimit(int lines);

    // Segments with isOutside() in red. Takes effect with the next update()
    bool showOutside() const { return m_showOutside; }
    void setShowOutside(bool show) { m_showOutside = show; }

    // Another thread may do the work of the next update() beforehand with prepare(), as long
    // as nothing is drawn or set here. It counts if usePrepared() follows that update()
    void prepare(GcodeViewParse *viewParser);
    void usePrepared();

    bool geometryUpdated();

    QColor colorNormal() const;
    void setColorNormal(const QColor &colorNormal);

    QColor colorHighlight() const;
    void setColorHighlight(const QColor &colorHighlight);

    QColor colorZMovement() const;
    void setColorZMovement(const QColor &colorZMovement);

    QColor colorDrawn() const;
    void setColorDrawn(const QColor &colorDrawn);

    QColor colorStart() const;
    void setColorStart(const QColor &colorStart);

    QColor colorEnd() const;
    void setColorEnd(const QColor &colorEnd);

    bool getIgnoreZ() const;
    void setIgnoreZ(bool ignoreZ);

    bool getGrayscaleSegments() const;
    void setGrayscaleSegments(bool grayscaleSegments);

    GrayscaleCode grayscaleCode() const;
    void setGrayscaleCode(const GrayscaleCode &grayscaleCode);

    int grayscaleMin() const;
    void setGrayscaleMin(int grayscaleMin);

    int grayscaleMax() const;
    void setGrayscaleMax(int grayscaleMax);

    DrawMode drawMode() const;
    void setDrawMode(const DrawMode &drawMode);

signals:

public slots:

private slots:
    void onTimerVertexUpdate();

private:
    GcodeViewParse *m_viewParser;

    DrawMode m_drawMode;

    bool m_simplify;
    double m_simplifyPrecision;
    bool m_ignoreZ;
    bool m_grayscaleSegments;
    GrayscaleCode m_grayscaleCode;
    int m_grayscaleMin;
    int m_grayscaleMax;   

    QColor m_colorNormal;
    QColor m_colorDrawn;
    QColor m_colorHighlight;
    QColor m_colorZMovement;
    QColor m_colorStart;
    QColor m_colorEnd;

    QTimer m_timerVertexUpdate;

    QImage m_image;
    QList<int> m_indexes;
    bool m_geometryUpdated;

    QVector3D m_start;
    QVector3D m_end;

    int m_lineLimit = 0;
    bool m_showOutside = false;
    QVector<int> m_dots;                // segments that m_points stand for
    QVector<VertexData> m_preparedLines;
    QVector3D m_preparedStart;
    QVector3D m_preparedEnd;
    bool m_usePrepared = false;

    void makeVectors(GcodeViewParse *viewParser, QVector<VertexData> &lines, QVector3D &start, QVector3D &end);
    void makeDots();
    bool prepareVectors();
    bool updateVectors();
    bool prepareRaster();
    bool updateRaster();

    int getSegmentType(LineSegment *segment);
    float getSegmentLength(LineSegment* segment);
    QVector3D getSegmentColorVector(LineSegment *segment);
    QColor getSegmentColor(LineSegment *segment);
    void setImagePixelColor(QImage &image, double x, double y, QRgb color) const;
};

#endif // GCODEDRAWER_H