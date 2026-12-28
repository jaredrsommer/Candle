#ifndef ORIGINDRAWER_H
#define ORIGINDRAWER_H

#include "shaderdrawable.h"

class OriginDrawer : public ShaderDrawable
{
public:
    OriginDrawer();
    void setColors(const QColor &x, const QColor &y, const QColor &z);

protected:
    bool updateData();

private:
    // Of the X, Y and Z axis
    QVector3D m_colors[3] = { QVector3D(1, 0, 0), QVector3D(0, 1, 0), QVector3D(0, 0, 1) };
};

#endif // ORIGINDRAWER_H