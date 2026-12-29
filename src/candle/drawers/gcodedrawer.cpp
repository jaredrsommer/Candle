// This file is a part of "Candle" application.
// Copyright 2015-2025 Hayrullin Denis Ravilevich

#include "gcodedrawer.h"

namespace {

const char *const OUTSIDECOLOR = "#c9382b";
const int OUTSIDETYPE = 4;      // in getSegmentType()

// Parts outside that are shorter than this (mm) get a dot of this size (pixels)
const float DOTLENGTH = 3;
const float DOTSIZE = 5;

// Whether the last one goes back along the way from the first to the one before it, seen from
// above. False if a place is not known
bool turnsBack(const LineSegment &first, const LineSegment &before, const LineSegment &last)
{
    const QVector3D a = before.getEnd() - first.getStart(), b = last.getEnd() - last.getStart();
    return a.x() * b.x() + a.y() * b.y() < 0;
}

}

GcodeDrawer::GcodeDrawer() : QObject()
{   
    m_geometryUpdated = false;
    m_pointSize = 6;
    m_ignoreZ = false;
    m_grayscaleSegments = false;
    m_grayscaleCode = GcodeDrawer::S;
    m_grayscaleMin = 0;
    m_grayscaleMax = 255;
    m_drawMode = GcodeDrawer::Vectors;
    m_start = Util::nVector();
    m_end = Util::nVector();

    connect(&m_timerVertexUpdate, &QTimer::timeout, this, &GcodeDrawer::onTimerVertexUpdate);
    m_timerVertexUpdate.start(20);
}

void GcodeDrawer::update()
{
    m_indexes.clear();
    m_geometryUpdated = false;
    m_usePrepared = false;
    ShaderDrawable::update();
}

void GcodeDrawer::update(QList<int> indexes)
{
    // Store segments to update
    m_indexes += indexes;
}

bool GcodeDrawer::updateData()
{
    switch (m_drawMode) {
    case GcodeDrawer::Vectors:
        // All that is prepared comes first: the indexes are about places in it
        if (m_indexes.isEmpty() || m_usePrepared || (m_lineLimit && !m_geometryUpdated)) return prepareVectors();
        else return updateVectors();
    case GcodeDrawer::Raster:
        if (m_indexes.isEmpty()) return prepareRaster(); else return updateRaster();
    default:
        return true;
    }
}

void GcodeDrawer::drawPainter(QPainter &painter, const QMatrix4x4 &projection, double ratio)
{
    static auto polygon = QPolygon({ QPoint(0, 0), QPoint(-4, 32), QPoint(4, 32), QPoint(0, 0) });

    painter.setRenderHint(QPainter::Antialiasing);

    if (!Util::nIsNaN(m_start))
    {
        painter.save();

        painter.translate((projection * m_start).toPoint());
        painter.scale(1, -1);

        painter.setPen(QPen(m_colorStart));
        painter.setBrush(QBrush(m_colorStart));
        painter.drawPolygon(polygon);

        painter.restore();
    }

    if (!Util::nIsNaN(m_end))
    {
        painter.translate((projection * m_end).toPoint());
        painter.scale(1, -1);

        painter.setPen(QPen(m_colorEnd));
        painter.setBrush(QBrush(m_colorEnd));
        painter.drawPolygon(polygon);
    }
}

bool GcodeDrawer::prepareVectors()
{
    // Clear all vertex data
    m_lines.clear();
    m_points.clear();
    m_triangles.clear();
    m_start = Util::nVector();
    m_end = Util::nVector();

    // Delete texture on mode change
    if (m_texture)
    {
        m_texture->destroy();
        delete m_texture;
        m_texture = nullptr;
    }

    m_geometryUpdated = true;

    if (m_usePrepared)
    {
        // The indexes stay for the next update: what they stand for came after prepare()
        m_lines.swap(m_preparedLines);
        m_start = m_preparedStart;
        m_end = m_preparedEnd;
        m_usePrepared = false;

        return true;
    }

    makeVectors(m_viewParser, m_lines, m_start, m_end);
    if (m_showOutside) makeDots();
    m_indexes.clear();

    return true;
}

void GcodeDrawer::prepare(GcodeViewParse *viewParser)
{
    m_preparedLines.clear();
    m_preparedStart = Util::nVector();
    m_preparedEnd = Util::nVector();
    if (m_drawMode == GcodeDrawer::Vectors)
        makeVectors(viewParser, m_preparedLines, m_preparedStart, m_preparedEnd);
}

void GcodeDrawer::usePrepared()
{
    m_usePrepared = m_drawMode == GcodeDrawer::Vectors;
}

void GcodeDrawer::makeVectors(GcodeViewParse *viewParser, QVector<VertexData> &lines, QVector3D &start, QVector3D &end)
{
    auto *lineSegments = viewParser->getLineSegments();
    bool isFirstPointAdded = false;
    int lineSegmentsCount = lineSegments->count();
    VertexData vertex;
    bool simplify = m_simplify;
    double precision = m_simplifyPrecision;
    // Drawn last, or the others would cover the short ones
    QVector<VertexData> outsideLines;
    // Where the way turns back it is not cut short, or a relief would get ragged edges. Not
    // if there are so many of these places that the limit would be lost
    int turns = 0;

    // Fewer lines, and with them less precise ones, if there are too many
    if (m_lineLimit && lineSegmentsCount > m_lineLimit)
    {
        double length = 0;
        for (int i = 1; i < lineSegmentsCount; i++)
        {
            const double segment = getSegmentLength(&lineSegments->operator[](i));
            if (!qIsNaN(segment)) length += segment;
        }
        precision = simplify ? qMax(precision, length / m_lineLimit) : length / m_lineLimit;
        simplify = true;
        turns = m_lineLimit / 2;
    }

    for (int i = 0; i < lineSegmentsCount; i++)
    {
        auto *lineSegmentBegin = &lineSegments->operator[](i);
        auto lineSegmentEnd = lineSegmentBegin;

        // Find first point of toolpath
        if (!isFirstPointAdded)
        {
            if (qIsNaN(lineSegmentBegin->getEnd().x()) || qIsNaN(lineSegmentBegin->getEnd().y()))
                continue;

            // Store toolpath first point
            start = lineSegmentBegin->getEnd();
            if (m_ignoreZ || qIsNaN(start.z()))
                start.setZ(0);

            isFirstPointAdded = true;

            continue;
        }

        // Prepare vertices
        if (lineSegmentBegin->isFastTraverse())
        {
            vertex.type = VertexDataTypeDash;
            vertex.data = lineSegmentBegin->getStart();
        }
        else
        {
            vertex.type = VertexDataTypeLine;
        }

        // Simplify geometry
        auto lineSegmentType = getSegmentType(lineSegmentBegin);

        // Store vertex index. Of those outside it is known only at the end
        const bool outside = lineSegmentType & OUTSIDETYPE;
        const int vertexIndex = outside ? -2 - outsideLines.count() : lines.count();
        lineSegmentBegin->setVertexIndex(vertexIndex);

        if (simplify && i < lineSegmentsCount - 1)
        {
            double length = getSegmentLength(lineSegmentBegin);
            LineSegment *lineSegment;

            for (auto j = i + 1; j < lineSegmentsCount; j++)
            {
                lineSegment = &lineSegments->operator[](j);
                if (getSegmentType(lineSegment) != lineSegmentType)
                    break;

                length += getSegmentLength(lineSegment);
                if (length > precision)
                    break;

                if (turns > 0 && turnsBack(*lineSegmentBegin, *lineSegmentEnd, *lineSegment)) {
                    turns--;
                    break;
                }

                // There and back would become nothing at all
                if (outside && (lineSegment->getEnd() - lineSegmentBegin->getStart()).lengthSquared()
                        < (lineSegmentEnd->getEnd() - lineSegmentBegin->getStart()).lengthSquared())
                    break;

                lineSegmentEnd = lineSegment;
                lineSegmentEnd->setVertexIndex(vertexIndex);
                i = j;
            }
        }

        // Set color
        vertex.color = getSegmentColorVector(lineSegmentEnd);

        // Line start
        vertex.position = lineSegmentBegin->getStart();
        if (m_ignoreZ || qIsNaN(vertex.position.z()))
            vertex.position.setZ(0);
        (outside ? outsideLines : lines).append(vertex);

        // Line end
        vertex.position = lineSegmentEnd->getEnd();
        if (m_ignoreZ || qIsNaN(vertex.position.z()))
            vertex.position.setZ(0);
        (outside ? outsideLines : lines).append(vertex);

        // Store last toolpath point
        if (i == lineSegmentsCount - 1)
        {
            end = lineSegmentEnd->getEnd();
            if (m_ignoreZ || qIsNaN(end.z()))
                end.setZ(0);            
        }
    }

    if (outsideLines.isEmpty()) return;
    for (LineSegment &segment : *lineSegments)
        if (segment.vertexIndex() < -1) segment.setVertexIndex(lines.count() - 2 - segment.vertexIndex());
    lines += outsideLines;
}

// Without them a job that is only a little too big would show nothing red
void GcodeDrawer::makeDots()
{
    const QVector<LineSegment> &segments = *m_viewParser->getLineSegments();

    m_dots.clear();
    // The first one is not drawn
    for (int i = 1; i < segments.count(); i++) {
        if (!segments.at(i).isOutside()) continue;

        const int first = i;
        QVector3D low = segments.at(i).getStart(), high = low;
        for (; i < segments.count() && segments.at(i).isOutside(); i++) {
            low = Util::nMin(low, segments.at(i).getEnd());
            high = Util::nMax(high, segments.at(i).getEnd());
        }
        if ((high - low).length() >= DOTLENGTH) continue;

        VertexData dot;
        dot.type = VertexDataTypePoint;
        dot.data = QVector3D(DOTSIZE, 0, 0);
        dot.color = getSegmentColorVector(const_cast<LineSegment*>(&segments.at(first)));
        dot.position = segments.at(first).getEnd();
        if (m_ignoreZ || qIsNaN(dot.position.z())) dot.position.setZ(0);
        m_points.append(dot);
        m_dots.append(first);
    }
}

bool GcodeDrawer::updateVectors()
{
    // Update vertices
    QVector<LineSegment> *list = m_viewParser->getLineSegments();

    auto isVbo = m_vbo.isCreated();
    auto firstVertexIndex = -1;
    auto lastVertexIndex = -1;

    // Remove duplicates and sort
    std::sort(m_indexes.begin(), m_indexes.end());
    auto last = std::unique(m_indexes.begin(), m_indexes.end());
    m_indexes.erase(last, m_indexes.end());

    // Update vertices for each line segment
    foreach (int i, m_indexes)
    {
        // Update vertex pair
        if (i < 0 || i > list->count() - 1)
            continue;

        auto vertexIndex = list->at(i).vertexIndex();

        if (vertexIndex >= 0 && vertexIndex + 1 < m_lines.count())
        {
            // Update vertex data
            auto color = getSegmentColorVector(&list->operator[](i));
            m_lines[vertexIndex].color = color;
            m_lines[vertexIndex + 1].color = color;

            // Prepare vertex indexes
            if (firstVertexIndex == -1)
            {
                firstVertexIndex = vertexIndex;
                lastVertexIndex = vertexIndex;
            }
            else
            {
                firstVertexIndex = qMin(firstVertexIndex, vertexIndex);
                lastVertexIndex = qMax(lastVertexIndex, vertexIndex);            
            }
        }
    }

    if (isVbo && firstVertexIndex != -1)
    {
        glBufferSubData(GL_ARRAY_BUFFER,
            firstVertexIndex * sizeof(VertexData),
            (lastVertexIndex - firstVertexIndex + 2) * sizeof(VertexData),
            m_lines.data() + firstVertexIndex
        );
    }

    // The dots are drawn over, too
    for (int i = 0; i < m_points.count() && i < m_dots.count() && m_dots.at(i) < list->count(); i++)
        m_points[i].color = getSegmentColorVector(&list->operator[](m_dots.at(i)));
    if (isVbo && !m_points.isEmpty())
        glBufferSubData(GL_ARRAY_BUFFER, (m_triangles.count() + m_lines.count()) * sizeof(VertexData),
            m_points.count() * sizeof(VertexData), m_points.constData());

    m_indexes.clear();

    return !isVbo;
}

bool GcodeDrawer::prepareRaster()
{
    const int maxImageSize = 8192;

    // Generate image
    QImage image;

    if (m_viewParser->getModelResolution().width() <= maxImageSize &&
            m_viewParser->getModelResolution().height() <= maxImageSize)
    {
        image = QImage(m_viewParser->getModelResolution(), QImage::Format_RGB888);
        image.fill(Qt::white);

        QVector<LineSegment> *list = m_viewParser->getLineSegments();

        double pixelSize = m_viewParser->getModelMinLineLength();
        QVector3D origin = m_viewParser->getViewLowerBounds();

        for (int i = 0; i < list->count(); i++) {
            if (!qIsNaN(list->at(i).getEnd().length())) {
                setImagePixelColor(image, (list->at(i).getEnd().x() - origin.x()) / pixelSize,
                                   (list->at(i).getEnd().y() - origin.y()) / pixelSize, getSegmentColor(&list->operator[](i)).rgb());
            }
        }
    }

    // Create vertices array
    // Clear all vertex data
    m_lines.clear();
    m_points.clear();
    m_triangles.clear();

    if (m_texture) {
        m_texture->destroy();
        delete m_texture;
        m_texture = NULL;
    }

    QVector<VertexData> vertices;
    VertexData vertex;

    // Set color
    vertex.color = Util::colorToVector(Qt::red);

    // Set data type
    vertex.type = VertexDataTypeTriangle;

    // Rect
    vertex.data = QVector3D(0, 0, 0);
    vertex.position = QVector3D(getViewLowerBounds().x(), getViewLowerBounds().y(), 0);
    vertices.append(vertex);

    vertex.data = QVector3D(0, 1, 1);
    vertex.position = QVector3D(getViewUpperBounds().x(), getViewUpperBounds().y(), 0);
    vertices.append(vertex);

    vertex.data = QVector3D(0, 0, 1);
    vertex.position = QVector3D(getViewLowerBounds().x(), getViewUpperBounds().y(), 0);
    vertices.append(vertex);

    vertex.data = QVector3D(0, 0, 0);
    vertex.position = QVector3D(getViewLowerBounds().x(), getViewLowerBounds().y(), 0);
    vertices.append(vertex);

    vertex.data = QVector3D(0, 1, 0);
    vertex.position = QVector3D(getViewUpperBounds().x(), getViewLowerBounds().y(), 0);
    vertices.append(vertex);

    vertex.data = QVector3D(0, 1, 1);
    vertex.position = QVector3D(getViewUpperBounds().x(), getViewUpperBounds().y(), 0);
    vertices.append(vertex);

    if (!image.isNull()) {
        m_texture = new QOpenGLTexture(image);
        m_triangles += vertices;
        m_image = image;
    } else {
        for (int i = 0; i < vertices.count(); i++) vertices[i].data = QVector3D();
        m_lines += vertices;
        m_image = QImage();
    }

    m_geometryUpdated = true;
    m_indexes.clear();
    return true;
}

bool GcodeDrawer::updateRaster()
{
    if (!m_image.isNull()) {

        QVector<LineSegment> *list = m_viewParser->getLineSegments();

        double pixelSize = m_viewParser->getModelMinLineLength();
        QVector3D origin = m_viewParser->getViewLowerBounds();

        foreach (int i, m_indexes) {
            if (i < 0 || i >= list->count()) continue;
            setImagePixelColor(m_image, (list->at(i).getEnd().x() - origin.x()) / pixelSize,
                               (list->at(i).getEnd().y() - origin.y()) / pixelSize, getSegmentColor(&list->operator[](i)).rgb());
        }

        if (m_texture) m_texture->setData(QOpenGLTexture::RGB, QOpenGLTexture::UInt8, m_image.bits());
    }

    m_indexes.clear();
    return false;
}

void GcodeDrawer::setImagePixelColor(QImage &image, double x, double y, QRgb color) const
{
    if (qIsNaN(x) || qIsNaN(y)) {
        return;
    };

    uchar* pixel = image.scanLine((int)y);

    *(pixel + (int)x * 3) = qRed(color);
    *(pixel + (int)x * 3 + 1) = qGreen(color);
    *(pixel + (int)x * 3 + 2) = qBlue(color);
}

QVector3D GcodeDrawer::getSegmentColorVector(LineSegment *segment)
{
    return Util::colorToVector(getSegmentColor(segment));
}

QColor GcodeDrawer::getSegmentColor(LineSegment *segment)
{
    if (segment->isHighlight()) return m_colorHighlight;//QVector3D(0.57, 0.51, 0.9);
    else if (segment->isDrawn()) return m_colorDrawn;//QVector3D(0.85, 0.85, 0.85);
    else if (m_showOutside && segment->isOutside()) return QColor(OUTSIDECOLOR);
    else if (segment->isFastTraverse()) return m_colorNormal;// QVector3D(0.0, 0.0, 0.0);
    else if (segment->isZMovement()) return m_colorZMovement;//QVector3D(1.0, 0.0, 0.0);
    else if (m_grayscaleSegments) switch (m_grayscaleCode) {
    case GcodeDrawer::S:
        return QColor::fromHsl(0, 0, qBound<int>(0, 255 - 255.0 / (m_grayscaleMax - m_grayscaleMin) * segment->getSpindleSpeed(), 255));
    case GcodeDrawer::Z:
        return QColor::fromHsl(0, 0, qBound<int>(0, 255 - 255.0 / (m_grayscaleMax - m_grayscaleMin) * segment->getStart().z(), 255));
    }
    return m_colorNormal;//QVector3D(0.0, 0.0, 0.0);
}

int GcodeDrawer::getSegmentType(LineSegment* segment)
{
    return segment->isFastTraverse() + segment->isZMovement() * 2
        + (m_showOutside && segment->isOutside() ? OUTSIDETYPE : 0);
}

float GcodeDrawer::getSegmentLength(LineSegment* segment)
{
    return (segment->getEnd() - segment->getStart()).length();
}

QVector3D GcodeDrawer::getViewLowerBounds()
{
    QVector3D v = m_viewParser->getViewLowerBounds();
    if (m_ignoreZ) v.setZ(0);

    return v;
}

QVector3D GcodeDrawer::getViewUpperBounds()
{
    QVector3D v = m_viewParser->getViewUpperBounds();
    if (m_ignoreZ) v.setZ(0);

    return v;
}

QVector3D GcodeDrawer::getModelLowerBounds() {
    return m_viewParser->getModelLowerBounds();
}

QVector3D GcodeDrawer::getModelUpperBounds() {
    return m_viewParser->getModelUpperBounds();
}

void GcodeDrawer::setViewParser(GcodeViewParse* viewParser)
{
    m_viewParser = viewParser;
}

GcodeViewParse *GcodeDrawer::viewParser()
{
    return m_viewParser;
}
bool GcodeDrawer::simplify() const
{
    return m_simplify;
}

void GcodeDrawer::setSimplify(bool simplify)
{
    m_simplify = simplify;
}
double GcodeDrawer::simplifyPrecision() const
{
    return m_simplifyPrecision;
}

void GcodeDrawer::setSimplifyPrecision(double simplifyPrecision)
{
    m_simplifyPrecision = simplifyPrecision;
}

void GcodeDrawer::setLineLimit(int lines)
{
    m_lineLimit = lines;
}

bool GcodeDrawer::geometryUpdated()
{
    return m_geometryUpdated;
}
QColor GcodeDrawer::colorNormal() const
{
    return m_colorNormal;
}

void GcodeDrawer::setColorNormal(const QColor &colorNormal)
{
    m_colorNormal = colorNormal;
}

QColor GcodeDrawer::colorHighlight() const
{
    return m_colorHighlight;
}

void GcodeDrawer::setColorHighlight(const QColor &colorHighlight)
{
    m_colorHighlight = colorHighlight;
}
QColor GcodeDrawer::colorZMovement() const
{
    return m_colorZMovement;
}

void GcodeDrawer::setColorZMovement(const QColor &colorZMovement)
{
    m_colorZMovement = colorZMovement;
}

QColor GcodeDrawer::colorDrawn() const
{
    return m_colorDrawn;
}

void GcodeDrawer::setColorDrawn(const QColor &colorDrawn)
{
    m_colorDrawn = colorDrawn;
}
QColor GcodeDrawer::colorStart() const
{
    return m_colorStart;
}

void GcodeDrawer::setColorStart(const QColor &colorStart)
{
    m_colorStart = colorStart;
}
QColor GcodeDrawer::colorEnd() const
{
    return m_colorEnd;
}

void GcodeDrawer::setColorEnd(const QColor &colorEnd)
{
    m_colorEnd = colorEnd;
}

bool GcodeDrawer::getIgnoreZ() const
{
    return m_ignoreZ;
}

void GcodeDrawer::setIgnoreZ(bool ignoreZ)
{
    m_ignoreZ = ignoreZ;
}

void GcodeDrawer::onTimerVertexUpdate()
{
    if (!m_indexes.isEmpty()) ShaderDrawable::update();
}

GcodeDrawer::DrawMode GcodeDrawer::drawMode() const
{
    return m_drawMode;
}

void GcodeDrawer::setDrawMode(const DrawMode &drawMode)
{
    m_drawMode = drawMode;
}

int GcodeDrawer::grayscaleMax() const
{
    return m_grayscaleMax;
}

void GcodeDrawer::setGrayscaleMax(int grayscaleMax)
{
    m_grayscaleMax = grayscaleMax;
}

int GcodeDrawer::grayscaleMin() const
{
    return m_grayscaleMin;
}

void GcodeDrawer::setGrayscaleMin(int grayscaleMin)
{
    m_grayscaleMin = grayscaleMin;
}

GcodeDrawer::GrayscaleCode GcodeDrawer::grayscaleCode() const
{
    return m_grayscaleCode;
}

void GcodeDrawer::setGrayscaleCode(const GrayscaleCode &grayscaleCode)
{
    m_grayscaleCode = grayscaleCode;
}

bool GcodeDrawer::getGrayscaleSegments() const
{
    return m_grayscaleSegments;
}

void GcodeDrawer::setGrayscaleSegments(bool grayscaleSegments)
{
    m_grayscaleSegments = grayscaleSegments;
}