// This file is a part of "Candle" application.

#include "portable.h"

#include <QFile>
#include <QSettings>

namespace
{
    QString s_settingsDir;
}

bool Portable::apply(const QString &appDir)
{
    s_settingsDir = QFile::exists(appDir + "/portable.ini") ? appDir + "/settings" : QString();

    if (active()) {
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, s_settingsDir);
        // QSettings also reads the system-wide files (C:\ProgramData on Windows),
        // which other users of the PC can write
        QSettings::setPath(QSettings::IniFormat, QSettings::SystemScope, s_settingsDir + "/system");
    }

    return active();
}

bool Portable::active()
{
    return !s_settingsDir.isEmpty();
}

QString Portable::settingsDir()
{
    return s_settingsDir;
}
