// This file is a part of "Candle" application.

#ifndef PORTABLE_H
#define PORTABLE_H

#include <QString>

// A file named "portable.ini" beside the program makes this copy keep its
// settings in its own "settings" folder instead of the registry, which every
// installed copy shares, and read none from outside its folder. The file is only a marker, its contents are ignored.
namespace Portable
{
    // Call before the first QSettings is created. Returns whether the marker was found.
    bool apply(const QString &appDir);

    // What the last apply() returned
    bool active();

    // The "settings" folder of a portable copy, empty when not portable
    QString settingsDir();
}

#endif // PORTABLE_H
