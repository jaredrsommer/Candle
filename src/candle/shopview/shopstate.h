// This file is a part of "Candle" application.

#ifndef SHOPSTATE_H
#define SHOPSTATE_H

#include <QString>
#include <QTime>
#include <QVector3D>

// Everything the shop view shows. Positions are millimetres.
struct ShopState
{
    enum Screen {
        Disconnected,
        Locked,         // neither homed nor unlocked
        Ready,
        Homing,
        Jogging,
        Cutting,
        Pausing,        // held, still braking
        Paused,
        ChangingTool,
        Stopping,
        Stopped,
        Alarm,
        RunningFromSd
    };

    Screen screen = Disconnected;
    QVector3D work, machine;
    bool homed = false;         // the machine position can be trusted
    bool unlocked = false;      // unlocked by hand, without homing
    bool hasProgram = false;
    QString file, coordinateSystem, notice;
    int alarm = 0;              // Grbl's code, 0 for none
    int line = 0, lines = 0;
    QTime elapsed, remaining;
    bool limitsKnown = false;   // homed and the size is known: go to zero and raise Z work
    double jogStep = 1;         // 0 for Hold
    int jogSpeed = 1;           // 0 slow, 1 medium, 2 fast
    int feedOverride = 100, spindleOverride = 100;
};

#endif // SHOPSTATE_H
