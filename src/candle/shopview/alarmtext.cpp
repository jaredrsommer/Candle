// This file is a part of "Candle" application.

#include "alarmtext.h"

#include <QCoreApplication>

static QString text(const char *source)
{
    return QCoreApplication::translate("AlarmText", source);
}

QString alarmText(int code)
{
    switch (code) {
    case 1: return text(QT_TRANSLATE_NOOP("AlarmText",
        "The machine hit a limit switch. The position is lost: home it again."));
    case 2: return text(QT_TRANSLATE_NOOP("AlarmText",
        "The program asked for a move outside the machine's travel. The machine stopped before it."));
    case 3: return text(QT_TRANSLATE_NOOP("AlarmText",
        "The controller was reset while the machine was moving. The position is lost: home it again."));
    case 4: return text(QT_TRANSLATE_NOOP("AlarmText",
        "Probing did not start: the probe was already touching."));
    case 5: return text(QT_TRANSLATE_NOOP("AlarmText",
        "Probing failed: the probe did not touch anything."));
    case 6: return text(QT_TRANSLATE_NOOP("AlarmText",
        "Homing was stopped before it finished."));
    case 7: return text(QT_TRANSLATE_NOOP("AlarmText",
        "Homing failed: the safety door was opened."));
    case 8: return text(QT_TRANSLATE_NOOP("AlarmText",
        "Homing failed: a limit switch stayed pressed after backing off."));
    case 9: return text(QT_TRANSLATE_NOOP("AlarmText",
        "Homing failed: a limit switch was not found."));
    case 10: return text(QT_TRANSLATE_NOOP("AlarmText",
        "Homing failed: the second limit switch of an axis was not found."));
    default: return text(QT_TRANSLATE_NOOP("AlarmText", "Alarm %1")).arg(code);
    }
}
