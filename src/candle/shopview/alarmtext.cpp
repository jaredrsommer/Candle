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

QString errorText(int code)
{
    switch (code) {
    case 1: return text(QT_TRANSLATE_NOOP("AlarmText", "a word without its number or letter"));
    case 2: return text(QT_TRANSLATE_NOOP("AlarmText", "a number is not in a valid format"));
    case 3: return text(QT_TRANSLATE_NOOP("AlarmText", "this $ command is not known"));
    case 9: return text(QT_TRANSLATE_NOOP("AlarmText", "not possible in an alarm or during a jog"));
    case 11: return text(QT_TRANSLATE_NOOP("AlarmText", "the line is too long"));
    case 20: return text(QT_TRANSLATE_NOOP("AlarmText", "this controller does not know the command"));
    case 21: return text(QT_TRANSLATE_NOOP("AlarmText", "two commands that exclude each other"));
    case 22: return text(QT_TRANSLATE_NOOP("AlarmText", "no feed rate was set yet"));
    case 23: return text(QT_TRANSLATE_NOOP("AlarmText", "a command needs a whole number"));
    case 24: return text(QT_TRANSLATE_NOOP("AlarmText", "two commands that both need axis values"));
    case 25: return text(QT_TRANSLATE_NOOP("AlarmText", "a word is there twice"));
    case 26: return text(QT_TRANSLATE_NOOP("AlarmText", "axis values are missing"));
    case 27: return text(QT_TRANSLATE_NOOP("AlarmText", "the line number is not valid"));
    case 28: return text(QT_TRANSLATE_NOOP("AlarmText", "a P or L value is missing"));
    case 29: return text(QT_TRANSLATE_NOOP("AlarmText", "this coordinate system does not exist here"));
    case 30: return text(QT_TRANSLATE_NOOP("AlarmText", "G53 works only with G0 and G1"));
    case 31: return text(QT_TRANSLATE_NOOP("AlarmText", "axis values without a use"));
    case 32: return text(QT_TRANSLATE_NOOP("AlarmText", "the arc has no end point in its plane"));
    case 33: return text(QT_TRANSLATE_NOOP("AlarmText", "the target of the move is not valid"));
    case 34: return text(QT_TRANSLATE_NOOP("AlarmText", "the arc's radius is not possible"));
    case 35: return text(QT_TRANSLATE_NOOP("AlarmText", "the arc has no center"));
    case 36: return text(QT_TRANSLATE_NOOP("AlarmText", "words without a use"));
    case 37: return text(QT_TRANSLATE_NOOP("AlarmText", "G43.1 works only with Z here"));
    case 38: return text(QT_TRANSLATE_NOOP("AlarmText", "the tool number is too high"));
    default: return QString();
    }
}
