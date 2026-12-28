// This file is a part of "Candle" application.
// Copyright 2015-2025 Hayrullin Denis Ravilevich

#include "origindrawer.h"

OriginDrawer::OriginDrawer()
{
    setWorldScale(10.0);
}

void OriginDrawer::setColors(const QColor &x, const QColor &y, const QColor &z)
{
    m_colors[0] = Util::colorToVector(x);
    m_colors[1] = Util::colorToVector(y);
    m_colors[2] = Util::colorToVector(z);
    update();
}

bool OriginDrawer::updateData()
{
    m_lines = {
        // X-axis
        {QVector3D(0, 0, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(1.0f, 0, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.8f, 0.05f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.8f, -0.05f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(1.0f, 0, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.8f, 0.05f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.8f, -0.05f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(1.0f, 0, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},

        // Y-axis
        {QVector3D(0, 0, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0, 1.0f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(-0.05f, 0.8f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.05f, 0.8f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0, 1.0f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(-0.05f, 0.8f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.05f, 0.8f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0, 1.0f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},

        // Z-axis
        {QVector3D(0, 0, 0), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0, 0, 1.0f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0, 0, 1.0f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(-0.05f, 0, 0.8f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(-0.05f, 0, 0.8f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.05f, 0, 0.8f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.05f, 0, 0.8f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0, 0, 1.0f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},

        // 2x2 rect
        {QVector3D(0.1f, 0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(-0.1f, 0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(-0.1f, 0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(-0.1f, -0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(-0.1f, -0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.1f, -0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.1f, -0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.1f, 0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},

        // X-label
        {QVector3D(0.85f, 0.3f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(1.0f, 0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.85f, 0.1f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(1.0f, 0.3f, 0), QVector3D(1.0f, 0, 0), QVector3D(), VertexDataTypeLine},

        // Y-label
        {QVector3D(0.1f, 1.0f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.175f, 0.9f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.175f, 0.9f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.25f, 1.0f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.175f, 0.9f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.175f, 0.8f, 0), QVector3D(0, 1.0f, 0), QVector3D(), VertexDataTypeLine},

        // Z-label
        {QVector3D(0.1f, 0, 0.8f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.25f, 0, 0.8f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.1f, 0, 0.8f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.25f, 0, 1.0f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.1f, 0, 1.0f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine},
        {QVector3D(0.25f, 0, 1.0f), QVector3D(0, 0, 1.0f), QVector3D(), VertexDataTypeLine}
    };

    for (VertexData &vertex : m_lines)
        vertex.color = vertex.color.x() * m_colors[0] + vertex.color.y() * m_colors[1]
            + vertex.color.z() * m_colors[2];

    return true;
}