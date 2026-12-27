// This file is a part of "Candle" application.

#include "portable.h"

#include <QFile>
#include <QSettings>

namespace
{
    bool s_active = false;
}

bool Portable::apply(const QString &appDir)
{
    s_active = QFile::exists(appDir + "/portable.ini");

    if (s_active) {
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, appDir + "/settings");
    }

    return s_active;
}

bool Portable::active()
{
    return s_active;
}
