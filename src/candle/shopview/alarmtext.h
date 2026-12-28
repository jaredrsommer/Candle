// This file is a part of "Candle" application.

#ifndef ALARMTEXT_H
#define ALARMTEXT_H

#include <QString>

// What a Grbl alarm code means, in plain words
QString alarmText(int code);
// And one of its error codes, as far as a program can cause it. Nothing for others
QString errorText(int code);

#endif // ALARMTEXT_H
