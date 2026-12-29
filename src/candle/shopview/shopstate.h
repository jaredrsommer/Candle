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

    // What is said over the 3D view. The first of these that is so
    enum Panel {
        NoPanel,
        AlarmPanel,
        ErrorPanel,             // lines of the program were refused: skip them, or stop
        ToolCommandsPanel,      // whether to send the tool change commands
        WaitingPanel,           // M0: the program waits for the operator, and not for a pause to end
        ToolChangePanel,        // M6: until resume
        MessagePanel            // the job is done, for example
    };

    Screen screen = Disconnected;
    QVector3D work, machine;
    bool homed = false;         // the machine position can be trusted
    bool unlocked = false;      // unlocked by hand, without homing
    bool hasProgram = false;
    QString file, coordinateSystem, notice;
    int alarm = 0;              // Grbl's code, 0 for none
    Panel panel = NoPanel;
    QString errors;             // refused lines, as frmMain lists them
    bool leftRunning = false;   // by a lost connection, with the spindle on or moving
    bool doorOpen = false;      // the safety door
    bool held = false;          // by the door, also when it is closed again, or by a hold
    bool onlyReleases = false;  // resume lets the machine go, and the job still waits after that
    int waitingLine = 0;        // of the M0; -1 for one of the tool change commands
    QString waitingComment;     // what the program says about it
    bool spindleTurns = false;  // during that, and during a tool change
    bool spindleMayTurn = false;
    bool spindleReturns = false;    // the door switched it off, and the release switches it on again
    bool mayWaitAgain = false;  // something in front of it may be held, too
    bool changingTool = false;  // after an M6 and until resume, also during a jog
    QString messageTitle, messageText;
    bool job = false;           // a program is being sent, whatever else goes on
    int line = 0, lines = 0;
    QTime elapsed;
    int remaining = -1;         // seconds for the lines that are left. -1: not known
    bool sizeKnown = false;     // the controller told the machine's travel
    bool limitsKnown = false;   // homed and the size is known: go to zero and raise Z work
    QString fit;                // whether the program stays within the travel, or why nobody knows
    bool fitProblem = false;    // it does not
    bool zeroInReach = false;   // X0 Y0 is where the machine can go
    double jogStep = 1;         // 0 for Hold
    int jogSpeed = 1;           // 0 slow, 1 medium, 2 fast
    int feedOverride = 100, spindleOverride = 100;
    bool stale = false;         // no report came for too long: positions and screen are old
    bool loading = false;       // a file is being opened

    // Whether the controller would do it now. A button is enabled only if it would
    bool mayHome = false, mayUnlock = false, mayStart = false, mayPause = false, mayResume = false;
    bool mayStop = false, mayJog = false, mayZero = false, mayGoToXY0 = false, mayRaiseZ = false;
    bool mayOverride = false, mayOpen = false, maySkip = false;
};

#endif // SHOPSTATE_H
