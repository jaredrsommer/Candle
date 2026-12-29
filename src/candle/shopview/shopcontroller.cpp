// This file is a part of "Candle" application.

#include "shopcontroller.h"

#include <QAbstractButton>
#include <QApplication>
#include <QFileInfo>
#include <QMouseEvent>
#include <QRegularExpression>
#include <QScriptEngine>
#include <QWindow>

#include "../frmmain.h"
#include "../ui_frmmain.h"
#include "../parser/gcodepreprocessorutils.h"

namespace {

const int TIMERINTERVAL = 100;
const int FRESHTIME = 1000;         // a status report older than this proves nothing
const int QUERYTIME = 300;          // ask for a status when none came for this long
const int RESETTIME = 2000;         // for the controller to answer a reset
const int REQUESTTIME = 3000;       // home and unlock wait this long for a reset
const int STALETIME = 2000;         // without a report, and what is shown is old
const int SETTINGSTIME = 900;       // frmMain asks for the settings 1 s after a reset
const int SETTLETIME = 3000;        // and gets no answer if it takes longer than this

// A key that is held repeats, after a delay of its own. This many ticks of the
// timer without a key event, and none is held any more
const int QUIETTICKS = 25;

const double JOGSPEEDS[] = { 100, 500, 1500 };      // mm/min
const double ZSPEED = 400;
const double RAISE = 10;            // mm
const double SAFEHEIGHT = 5;        // mm above work zero
const double SMALLEST = 0.001;      // mm, what is sent
const double ROUNDING = 0.01;       // mm, a zero set at the end of a jog is off by part of a step

// Step jogs under way at a time: one that runs and one that waits for it. With a report
// every 40 ms that is enough for fast clicking, and after the last click at most
// two steps are still to come
const int MAXJOGS = 2;
const int TIMESTIME = 5000;         // between two calculations of the time that a file takes
const int TAPTIME = 500;            // a tap that waits longer for a report is dropped

const int LONGESTWORD = 8;          // of a file, in the header

const int CLOSETIME = 1000;         // for a jog to end when Candle is closed

const qint64 LONGAGO = -1000000;

// Whether the machine may move because of a line. Candle itself sends spindle
// speeds now and then, also with the machine at rest, and this class sends G5x
bool mayMove(const QString &command)
{
    static const QRegularExpression still("^\\s*(S[\\d.]+|G5[4-9])\\s*$", QRegularExpression::CaseInsensitiveOption);

    if (command.startsWith("$J", Qt::CaseInsensitive)) return true;
    return !command.startsWith('$') && !command.startsWith('[') && !still.match(command).hasMatch();
}

QString words(const QString &command)
{
    return GcodePreprocessorUtils::removeComment(command).toUpper().remove(' ').remove('\t');
}

// Whether a line, from words(), may take the machine to another place. Jogs are not
// meant here. A dwell does not, nor does setting a zero
bool mayTravel(const QString &words)
{
    static const QRegularExpression still("^(G4P[\\d.]+|G10L20P\\d[XYZ\\d.]+)$");
    return !words.startsWith('$') && mayMove(words) && !still.match(words).hasMatch();
}

// Whether a line, from words(), changes where a program goes or how it is read
bool changesZero(const QString &words)
{
    static const QRegularExpression change("G(10|92|43|49|28\\.1|30\\.1)(?!\\d)|^\\$(RST|N|13=)");
    return words.contains(change);
}

// A travel setting, or all of them
bool changesSize(const QString &words)
{
    static const QRegularExpression change("^\\$(0*13[012](\\.0*)?=|RST=)");
    return words.contains(change);
}

bool changesModes(const QString &words)
{
    static const QRegularExpression change("G(1[789]|2[01]|9[01]|5[4-9])(?![\\d.])|M0*(2|30)(?!\\d)");
    return words.contains(change);
}

// Whether a command is one line that words() leaves nothing out of. Grbl gets the raw text:
// a line ends in a comment too, and a real-time character counts anywhere. What Latin-1
// does not have is sent as "?"
bool isPlain(const QString &command)
{
    static const QRegularExpression plain("\\A[^\\x00-\\x08\\x0A-\\x1F\\x7F-\\x{FFFF}!?~();]*(\\r\\n|\\r|\\n)?\\z");
    return plain.match(command).hasMatch();
}

// Whether a line, from words(), does nothing but turn the spindle or the coolant off
bool turnsOff(const QString &words)
{
    static const QRegularExpression off("\\A(M0*[59])+\\z");
    return off.match(words).hasMatch();
}

QString number(double mm)
{
    return QString::number(qRound64(mm / SMALLEST) * SMALLEST, 'g', 10);
}

// The coordinate system a line selects, or nothing
QString systemOf(const QString &words)
{
    static const QRegularExpression system("G5[4-9](?![\\d.])");
    return system.match(words).captured(0);
}

bool startsSpindle(const QString &words)
{
    static const QRegularExpression on("M0*[34](?!\\d)");
    return words.contains(on);
}

}

// The last good one stays if a number cannot be read: as 0 it would be another place
bool ShopController::readVector(const QString &line, const QString &name, QVector3D &value) const
{
    const int start = line.indexOf(name);
    if (start < 0) return false;

    // With an end after the third number: a line that was cut off may end in the middle of it
    static const QRegularExpression separator("[,|>]");
    const QStringList parts = line.mid(start + name.length(), 60).split(separator);
    if (parts.count() < 4) return false;

    QVector3D read;
    for (int i = 0; i < 3; i++) {
        bool ok;
        const double number = parts.at(i).toDouble(&ok);
        if (!ok || !qIsFinite(number)) return false;
        read[i] = m_main->toMetric(number);
    }
    value = read;
    return true;
}

ShopController::ShopController(frmMain *mainWindow) :
    QObject(mainWindow),
    m_main(mainWindow),
    m_resetTime(LONGAGO),
    m_readyTime(LONGAGO)
{
    m_clock.start();
    m_timer.setInterval(TIMERINTERVAL);

    connect(&m_timer, &QTimer::timeout, this, &ShopController::onTimer);
    connect(m_main, &frmMain::senderStateChanged, this, &ShopController::onSenderStateChanged);
    connect(m_main, &frmMain::statusReceived, this, &ShopController::notify);
    // A key that is held repeats in another window meanwhile
    connect(qApp, &QGuiApplication::focusWindowChanged, this, [=](QWindow *window) {
        m_quietTicks = 0;
        // The release may go to the other window
        if (window != m_main->windowHandle()) jogEnd();
    });
}

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

void ShopController::setActive(bool active)
{
    if (m_active == active) return;

    m_active = active;
    if (!active) {
        m_questions.endAll(ShopQuestions::ViewSwitched);
        closeMessage();
    }
    m_silentTicks = 0;
    // First: ending a job would switch keyboard control on again, and it be refused
    // before switchJogging() has seen that it was on
    switchJogging();
    if (active) {
        // The classic view goes on waiting for answers after an alarm
        if (m_alarm && !m_main->m_reseting) endJob();
        // For the scripts, too. It has to come before frmMain's filter, which turns
        // keys into jogs, and the last one installed comes first
        qApp->installEventFilter(this);
        m_timer.start();
    } else {
        m_request = NoRequest;
    }
    m_main->updateMachineBounds();      // the outline is hidden until the machine is homed

    notify();
}

void ShopController::home()
{
    if (!mayHome()) return;

    closeMessage();
    ask(HomeRequest);
    notify();
}

void ShopController::unlock()
{
    if (!mayUnlock()) return;

    ask(UnlockRequest);
    notify();
}

void ShopController::start()
{
    if (!mayStart()) return;

    m_main->on_cmdFileSend_clicked();
    notify();
}

void ShopController::pause()
{
    if (!mayPause()) return;

    m_held = true;
    m_mayHoldAgain = true;
    apply(m_hold.pause(m_holdTime));
    notify();
}

void ShopController::resume()
{
    if (!mayResume()) return;

    if (m_hold.phase() == HoldSequence::Paused) {
        apply(m_hold.resume());
        released();
        continueSending();
    } else if (!onlyReleases() && (m_main->m_senderState == frmMain::SenderPaused
            || m_main->m_senderState == frmMain::SenderChangingTool)) {
        // Paused in the classic view, or by M6
        m_main->ui->cmdFilePause->click();
    } else {
        // Held by something else
        apply(HoldSequence::SendResume);
        released();
    }
    notify();
}

void ShopController::stop()
{
    if (!mayStop()) return;

    m_stopped = true;
    m_request = NoRequest;

    // Nothing that waits in Candle may follow
    m_main->m_queue.clear();
    m_main->m_aborting = false;
    cutOff();

    if (!m_main->m_resetCompleted) {
        // A reset is under way. Repeat it only if nothing answered
        if (m_clock.elapsed() - m_resetTime >= RESETTIME) reset(true);
    } else {
        // A jog cancel alone would leave the spindle and the job running
        m_resetAfterJog = m_main->m_senderState != frmMain::SenderStopped || !isSpindleOff();

        // The machine may have been released since the last report, so ask for
        // the hold again: at rest it is confirmed at once
        HoldSequence::Motion now = motion();
        if (now == HoldSequence::HoldDone) now = HoldSequence::Running;

        apply(m_hold.stop(now, m_holdTime));
    }

    m_timer.start();
    notify();
}

void ShopController::jogStart(QVector3D direction)
{
    if (!m_active) return;

    // Another direction: the old one ends now, whatever becomes of the new one
    jogEnd();
    if (m_goTo != NotGoing) endJog();

    for (int i = 0; i < 3; i++) direction[i] = direction[i] > 0 ? 1 : direction[i] < 0 ? -1 : 0;
    if (!direction.isNull() && mayStartJog()) {
        closeMessage();
        m_jogDirection = direction;
        m_jogStep = m_step;
        m_jogFeed = JOGSPEEDS[m_jogSpeed];
        m_jogWaiting = true;
        startJog();
    }
    notify();
}

void ShopController::jogEnd()
{
    // The classic view ends its own jogs
    if (!m_active) return;

    m_letGo = m_jogWaiting && m_jogStep > 0;
    m_jogWaiting = false;
    m_tapped = false;
    if (m_holding) endJog();
    else if (m_jogs > 0) removeQueuedJogs();
}

// The press that jogEnd() took back just now was a whole tap on a step. Did the machine stand
// then? Only a report that was asked for after it can tell
void ShopController::jogTapped()
{
    if (!m_letGo || !m_active) return;

    m_letGo = false;
    m_jogWaiting = true;
    m_tapped = true;
    m_tapTime = m_clock.elapsed();
}

void ShopController::setStep(double mm)
{
    if (!(mm >= 0) || qIsInf(mm)) return;

    m_step = mm;
    notify();
}

void ShopController::setJogSpeed(int index)
{
    if (index < 0 || index > 2) return;

    m_jogSpeed = index;
    notify();
}

void ShopController::zero(QString axes)
{
    static const QRegularExpression valid("^[XYZ]0( [XYZ]0)*$");

    if (!mayZero() || !valid.match(axes).hasMatch()) return;

    closeMessage();
    m_main->sendCommand(QString("G10 L20 P%1 %2").arg(m_coordinateSystem.mid(1).toInt() - 53).arg(axes),
        -1, m_main->m_settings->showUICommands());
    notify();
}

void ShopController::goToXY0()
{
    if (!mayGoToXY0()) return;

    closeMessage();
    // Never down, and never into the end of travel
    m_safeHeight = qMax<double>(m_position.z(),
        qMin<double>(m_workOffset.z() + SAFEHEIGHT, m_limits.max().z() - MachineLimits::CLEARANCE));
    m_goTo = Raising;
    m_jogs = 0;                 // no press sent this
    if (m_safeHeight - m_position.z() >= SMALLEST)
        sendJog("G90G53Z" + number(m_safeHeight), QVector3D(0, 0, 1), ZSPEED);
    else
        continueToZero();
    notify();
}

void ShopController::raiseZ()
{
    if (!mayRaiseZ()) return;

    closeMessage();
    const double distance = m_limits.jogDistance(2, 1, m_position.z(), RAISE);
    m_jogs = 0;                 // no press sent this
    if (distance >= SMALLEST) sendJog("G91Z" + number(distance), QVector3D(0, 0, 1), ZSPEED);
    notify();
}

void ShopController::changeFeedOverride(int percent)
{
    changeOverride(m_main->ui->slbFeedOverride, percent);
}

void ShopController::changeSpindleOverride(int percent)
{
    changeOverride(m_main->ui->slbSpindleOverride, percent);
}

// frmMain steers towards what the box is set to, with every report
void ShopController::changeOverride(SliderBox *box, int percent)
{
    if (!mayOverride()) return;

    const int value = box->isChecked() ? box->value() : 100;
    box->setValue(qBound(box->minimum(), value + percent, box->maximum()));
    box->setChecked(true);
    notify();
}

// ---------------------------------------------------------------------------
// Hooks
// ---------------------------------------------------------------------------

void ShopController::rawLine(const QString &line)
{
    static const QRegularExpression alarm("^ALARM:\\s*(\\d+)");

    if (line.startsWith('<')) {
        // Until the reset is answered these are reports from before it
        if (!m_main->m_reseting) statusLine(line);
    } else if (line == "ok") {
        if (isHoming()) m_silentTicks = 0;      // reports come again
        answerLine(true);
    } else if (line.startsWith("error")) {
        answerLine(false);
    } else if (line.startsWith('[')) {
        infoLine(line);
    } else if (line.startsWith("ALARM")) {
        const QRegularExpressionMatch match = alarm.match(line);
        if (match.hasMatch()) alarmLine(match.captured(1).toInt());
    } else if (m_main->dataIsReset(line)) {
        bannerLine();
    }
}

void ShopController::resetSent()
{
    if (!m_ownReset) {
        // In check mode lines are only checked
        const bool moving = !m_checkMode && (isHoming() || isMovePending()
            || m_moveAnswered || m_jogAnswered
            || m_deviceState == frmMain::DeviceRun || m_deviceState == frmMain::DeviceJog
            || m_deviceState == frmMain::DeviceHome || m_deviceState == frmMain::DeviceHold1);

        if (moving) forgetPosition();
        m_request = NoRequest;
        m_resetDue = false;
        m_leftRunning = false;
        m_stopped = false;
        // Leaving check mode: the classic view would restore the offsets itself
        if (m_active) m_main->m_aborting = false;
    }

    if (m_active) cutOff();
    keepChosenSystem();
    forgetOffsets(m_active || m_ownReset);
    m_hold.clear();
    m_held = false;
    m_settled = false;
    m_queries.clear();
    m_silentTicks = 0;
    m_resetTime = m_clock.elapsed();
    m_readyTime = m_resetTime;              // at the earliest: isSettled() counts from it
}

void ShopController::connectionChanged()
{
    const bool working = m_main->m_senderState != frmMain::SenderStopped || m_main->m_sdRun
        || m_spindle == SpindleOn || isHoming() || isMovePending() || isJogUnderWay()
        || m_deviceState == frmMain::DeviceRun || m_deviceState == frmMain::DeviceHome;

    m_hold.clear();
    m_held = false;
    m_request = NoRequest;
    m_stopped = false;
    m_alarm = 0;
    m_alarmNeedsReset = false;
    m_queries.clear();
    m_silentTicks = 0;

    if (isConnected() && !m_main->m_settings->resetOnConnection()) m_leftRunning = false;
    if (!isConnected() && m_active)
        m_leftRunning = m_leftRunning || working;

    // The machine may go on with it by itself. It is ended as soon as it can be reached
    if (!isConnected() && m_active)
        m_jogLost = m_jogLost || isJogUnderWay();

    // Opening the port resets most controllers, so after a lost connection the
    // coordinate system has to be restored as after a reset
    forgetPosition();
    forgetOffsets(m_active);
    if (!m_active) m_notice.clear();
    m_spindle = SpindleUnknown;

    // Settings are asked for in a second, reset or not
    m_settled = false;
    m_readyTime = m_clock.elapsed();
    m_resetDue = isConnected() && m_main->m_settings->resetOnConnection();

    // What was under way cannot go on over a new connection
    if (m_active) endJob();
    if (isConnected() && m_jogLost) {
        m_jogLost = false;
        m_jogEnding = true;
        m_timer.start();
        m_main->m_currentConnection->send("\x85");
    }
    notify();
}

void ShopController::settingsReceived()
{
    const QMap<int, float> &settings = m_main->m_settings->deviceSettings();
    m_limits.setTravel(QVector3D(settings.value(130), settings.value(131), settings.value(132)));
    if (m_oldAnswers > 0) m_oldAnswers--; else m_sizeWanted = false;
    notify();
}

void ShopController::programLoading()
{
    m_dropped = false;
    closeMessage();
    if (m_active) {
        // What was wanted before must not start in the middle
        m_request = NoRequest;
        m_jogWaiting = false;
        m_goTo = NotGoing;
        m_main->updateMachineBounds();      // hidden meanwhile
    }
    notify();
}

void ShopController::programDropped()
{
    m_dropped = true;
}

bool ShopController::takesFile() const
{
    return !m_active || (!isLoading() && m_main->m_senderState == frmMain::SenderStopped);
}

bool ShopController::takesCommand(const QString &command)
{
    // Queries, unlocking and turning off go on, and what Candle itself sends at rest
    static const QRegularExpression still("^\\$([$#GINXC]|\\d+=.*)?$");
    if (!isOpeningFile()) return true;

    const QString line = words(command);
    if (isPlain(command)
            && (line.startsWith('$') ? line.contains(still) : !mayMove(line) || turnsOff(line))) return true;

    if (line == "$H") m_main->m_homing = false;
    m_main->ui->txtConsole->appendPlainText(tr("Not sent while a file is being opened: %1").arg(command));
    return false;
}

void ShopController::programLoaded()
{
    // The stop was about the program before, unless it is still going on
    if (screen() != ShopState::Stopping) m_stopped = false;
    if (m_active) m_main->updateMachineBounds();
    notify();
}

bool ShopController::waitsForIdle() const
{
    // The answer to the last line only says that it was read. The classic view
    // takes the job for finished if the last report, from before a short job or
    // from a hold, was not "Run"
    return (m_active || m_held) && m_main->m_deviceState != frmMain::DeviceCheck;
}

bool ShopController::isAtRest() const
{
    if (!m_active && !m_held) return false;

    // One "Idle" may slip out before Grbl starts on what it has read
    return m_main->m_deviceState == frmMain::DeviceHold0 || m_main->m_deviceState == frmMain::DeviceHold1
        || m_idleReports > 1;
}

bool ShopController::jobEnded(int stops) const
{
    return stopping() || (m_active
        && (m_main->m_senderState == frmMain::SenderStopped || m_stops != stops));
}

// ---------------------------------------------------------------------------
// Scripts
// ---------------------------------------------------------------------------

void ShopController::addScriptEngine(QScriptEngine *engine)
{
    m_engines.removeAll(QPointer<QScriptEngine>());
    m_engines.append(engine);
}

bool ShopController::isScriptStopped(QScriptEngine *engine) const
{
    return engine && m_stoppedEngines.contains(engine);
}

bool ShopController::takesRuntimeCommand(const QString &command) const
{
    // Until a stop is over nothing may release the machine. A reset may come
    // from anywhere: the emergency button is a script too
    static const QRegularExpression starts("[~A-Za-z$]");
    const bool refused = isOpeningFile() && command.contains(starts)
        && !(isPlain(command) && turnsOff(words(command)));
    return (!stopping() && !refused) || command == "\x18";
}

void ShopController::runtimeCommandSent(const QString &command)
{
    // A whole line sent this way is in no list of commands
    static const QRegularExpression line("[A-Za-z$]");
    if (!command.contains(line)) return;

    m_rawLines = true;
    m_spindle = SpindleUnknown;
    m_moveAnswered = true;
    m_placeChanged = true;
    m_systemAnswered = true;
    m_idleReports = 0;

    foreach (const QString &part, command.split(QRegularExpression("[\r\n]"))) {
        if (!changesSize(words(part))) continue;
        m_sizeWanted = true;
        // Asked before that, and not answered yet
        m_oldAnswers = 0;
        foreach (const CommandAttributes &ca, m_main->m_commands) m_oldAnswers += words(ca.command) == "$$";
        m_main->updateMachineBounds();
    }

    // Chosen by somebody else: that one stays
    if (!m_restoreSystem.isEmpty() && !systemOf(words(command)).isEmpty()) {
        m_restoreSystem.clear();
        m_restoreSent = false;
        // Unless the reset swallows it
        if (!m_main->m_resetCompleted) addNotice(tr("The coordinate system is G54 now. Check zero before starting."));
    }
}

bool ShopController::eventFilter(QObject *obj, QEvent *event)
{
    if (event->type() == QEvent::ShortcutOverride || event->type() == QEvent::KeyPress
            || event->type() == QEvent::KeyRelease) {
        m_quietTicks = 0;
        // The space bar pushes the button that has the focus
        if (m_keysHeld && event->type() == QEvent::KeyPress
                && static_cast<QKeyEvent*>(event)->key() == Qt::Key_Space
                && jogButtons().contains(qobject_cast<QAbstractButton*>(obj))) return true;
    }

    // Nobody can let go of a button that is not there any more
    if (obj == m_main) {
        if (event->type() == QEvent::Hide
                || (event->type() == QEvent::WindowStateChange && m_main->isMinimized())) jogEnd();
        else if (event->type() == QEvent::Close && m_active) endJogBeforeClosing();
    }

    // A script that was running at a stop is over when its engine is idle. The
    // next one can only be started by an event, so this comes in time
    for (int i = m_stoppedEngines.count() - 1; i >= 0; i--) {
        QScriptEngine *engine = m_stoppedEngines.at(i);
        if (engine && engine->isEvaluating()) continue;

        m_stoppedEngines.removeAt(i);
        // An aborted engine would go on aborting its signal handlers
        if (engine) engine->evaluate("0");
    }
    return QObject::eventFilter(obj, event);
}

// ---------------------------------------------------------------------------
// Lines from the controller
// ---------------------------------------------------------------------------

void ShopController::statusLine(const QString &line)
{
    static const QRegularExpression name("^<([^|>,]*)");
    static const QRegularExpression spindle("\\|FS:[^,|>]*,0*[1-9]|\\|A:[^|>]*[SC]");

    const int stateBefore = m_deviceState;
    m_deviceState = m_main->m_deviceStatuses.key(name.match(line).captured(1), frmMain::DeviceUnknown);
    m_statusTime = m_clock.elapsed();
    // Answers come in order. Should one get lost, the next ones only seem older than they are
    if (!m_queries.isEmpty()) m_answeredQuery = m_queries.takeFirst();
    m_silentTicks = 0;
    m_idleReports = m_deviceState == frmMain::DeviceIdle ? m_idleReports + 1 : 0;
    m_justReset = false;
    m_moveAnswered = false;
    // A report that cannot be read does not say that a jog is over
    m_jogAnswered = m_deviceState == frmMain::DeviceUnknown
        && (m_jogAnswered || stateBefore == frmMain::DeviceJog);
    m_placeChanged = false;
    m_systemAnswered = false;
    // frmMain reads these only after this
    readVector(line, "MPos:", m_position);
    if (readVector(line, "WCO:", m_workOffset)) m_offsetKnown = true;
    // A speed of 0 does not say that it is off
    m_spindleTurns = line.contains(spindle);
    if (m_spindleTurns && m_spindle == SpindleOff) m_spindle = SpindleOn;

    switch (m_deviceState) {
    case frmMain::DeviceAlarm:
    case frmMain::DeviceSleep:
        forgetPosition();
        // Without its ALARM line: that got lost, but the job is over too
        if (m_active && m_main->m_senderState != frmMain::SenderStopped) endJob();
        break;
    case frmMain::DeviceUnknown:
        break;
    default:
        m_alarm = 0;        // unlocked or homed
        m_alarmNeedsReset = false;
    }

    const HoldSequence::Phase before = m_hold.phase();
    const HoldSequence::Action action = m_hold.status(motion(), m_holdTime);
    apply(action);

    if (before != HoldSequence::None && m_hold.phase() == HoldSequence::None
            && action == HoldSequence::Nothing) {
        if (before == HoldSequence::Stopping) {
            if (m_resetAfterJog) reset(false); else cutOff();
        } else {
            continueSending();      // released, but not by resume()
        }
    }

    announce();
    findDirections();
    if (isJogOver()) m_jogs = 0;
    continueEndingJog();
    restoreCoordinateSystem();
    askForSize();
    continueToZero();
    startJog();
    // It moved, so the tap is not kept
    if (m_tapped && m_answeredQuery >= m_tapTime) {
        m_tapped = false;
        m_jogWaiting = false;
    }
}

void ShopController::answerLine(bool ok)
{
    if (m_main->m_commands.isEmpty() || !m_main->m_resetCompleted) return;

    static const QRegularExpression temporaryZero("G92(\\.[123])?(?!\\d)");
    static const QRegularExpression programEnd("M(0*2|30)(?!\\d)");
    static const QRegularExpression spindleOff("^[^(]*M0*(5|2|30)(?!\\d)");

    const QString command = words(m_main->m_commands.first().command);

    if (!ok && m_main->m_commands.first().tableIndex > -1) m_lineRefused = true;
    if (ok && changesZero(command)) m_offsetKnown = false;

    if (command.startsWith('$')) {
        if (command == "$#" && m_clock.elapsed() - m_readyTime >= SETTINGSTIME) m_settled = true;
        if (!ok) return;

        if (changesSize(command)) {
            // Candle reads the settings only after a reset and homing
            m_sizeWanted = true;
            m_main->updateMachineBounds();
        }
        if (command.startsWith("$J")) {
            m_jogAnswered = true;
        } else if (command == "$H") {
            m_homed = true;
            m_directionsWanted = true;
            m_alarm = 0;
            m_alarmNeedsReset = false;
            m_stopped = false;
        } else if (command == "$X") {
            m_unlocked = true;
            m_alarm = 0;
            m_alarmNeedsReset = false;
            m_stopped = false;
        } else if (command == "$C" && !m_checkMode) {
            // What a checked program selects is undone by the reset at its end
            m_checkMode = true;
            m_uncheckedSystem = m_coordinateSystem;
            m_uncheckedZero = m_temporaryZero;
        }
        return;
    }

    if (mayMove(command)) {
        m_moveAnswered = true;
        m_idleReports = 0;
        if (mayTravel(command)) m_placeChanged = true;
    }
    if (startsSpindle(command)) m_spindle = SpindleOn;
    if (!ok) {
        if (m_restoreSent && command == m_restoreSystem) {
            m_restoreSystem.clear();
            m_restoreSent = false;
            addNotice(tr("The coordinate system is G54 now. Check zero before starting."));
        }
        return;
    }
    if (!startsSpindle(command) && command.contains(spindleOff) && !m_rawLines) m_spindle = SpindleOff;

    // Read from the answered lines: the $G of once a second comes too late
    const QString system = systemOf(command);
    if (!system.isEmpty()) {
        if (m_coordinateSystem != system) m_offsetKnown = false;
        m_coordinateSystem = system;
        m_systemAnswered = true;
        // Restored, or somebody chose another one meanwhile
        m_restoreSystem.clear();
        m_restoreSent = false;
    }
    if (command.contains("G92")) {
        const QRegularExpressionMatch match = temporaryZero.match(command);
        if (match.hasMatch()) {
            m_temporaryZero = match.captured(1).isEmpty() || match.captured(1) == ".3";
        }
    }
    if (command.contains("G43") || command.contains("G49")) m_toolOffset = command.contains("G43");
    readModes(command);
    if (command.contains('M') && command.contains(programEnd)) {
        if (m_coordinateSystem != "G54") m_offsetKnown = false;
        m_coordinateSystem = "G54";
        m_wrongModes &= FitNotes::Metric;
    }
}

// From an answered line or the answer to $G
void ShopController::readModes(const QString &words)
{
    static const QRegularExpression mode("G(17|18|19|20|21|90|91)(?![\\d.])");

    QRegularExpressionMatchIterator matches = mode.globalMatch(words);
    while (matches.hasNext()) {
        const int code = matches.next().captured(1).toInt();
        const int bit = code < 20 ? FitNotes::PlaneXY : code < 90 ? FitNotes::Metric : FitNotes::Absolute;
        if (code == 17 || code == 21 || code == 90) m_wrongModes &= ~bit; else m_wrongModes |= bit;
    }
}

void ShopController::infoLine(const QString &line)
{
    static const QRegularExpression system("\\bG5[4-9]\\b(?!\\.)");
    static const QRegularExpression offset("^\\[G92:([^\\]]*)");
    static const QRegularExpression spindleOn("\\bM[34]\\b");
    static const QRegularExpression spindleOff("\\bM5\\b");

    if (line.startsWith("[GC:")) {
        const QRegularExpressionMatch match = system.match(line);
        if (match.hasMatch() && m_main->m_resetCompleted) {
            if (m_coordinateSystem != match.captured(0)) m_offsetKnown = false;
            m_coordinateSystem = match.captured(0);
            readModes(line);
        }
        if (line.contains(spindleOn)) m_spindle = SpindleOn;
        else if (line.contains(spindleOff) && !m_rawLines) m_spindle = SpindleOff;
    } else if (line.startsWith("[G92:")) {
        m_temporaryZero = false;
        foreach (const QString &value, offset.match(line).captured(1).split(','))
            if (value.toDouble() != 0) m_temporaryZero = true;
    } else if (line.startsWith("[TLO:")) {
        m_toolOffset = line.mid(5).remove(']').toDouble() != 0;
    }
}

void ShopController::alarmLine(int code)
{
    const bool stopping = this->stopping();

    forgetPosition();
    m_alarm = code;
    // After a limit Grbl answers nothing but a reset
    m_alarmNeedsReset = code == 1 || code == 2;
    m_hold.clear();
    m_held = false;

    // The answer to a reset: the alarm changes nothing about that
    if (!m_main->m_reseting) {
        if (m_active || stopping) endJob();
        if (stopping) reset(true);
    }

    notify();
}

void ShopController::bannerLine()
{
    const qint64 now = m_clock.elapsed();

    // Two resets may be answered by one or by two banners
    const bool asked = m_main->m_reseting || now - m_resetTime < RESETTIME;

    // What was sent since the last banner is gone, asked or not
    if (m_active) cutOff();
    if (!m_main->m_reseting) {
        keepChosenSystem();
        forgetOffsets(m_active);
    }

    if (!asked) {
        // A power failure, the reset button, or an alarm
        forgetPosition();
        m_hold.clear();
        m_held = false;
        m_stopped = false;
        m_request = NoRequest;
    }

    m_alarmNeedsReset = false;
    m_spindle = SpindleOff;
    m_rawLines = false;
    m_justReset = true;
    m_settled = false;
    m_readyTime = now;
}

// ---------------------------------------------------------------------------
// Doing
// ---------------------------------------------------------------------------

void ShopController::apply(HoldSequence::Action action)
{
    switch (action) {
    case HoldSequence::SendHold:
        m_main->m_currentConnection->send("!");
        break;
    case HoldSequence::SendResume:
        m_main->m_currentConnection->send("~");
        break;
    case HoldSequence::SendJogCancel:
        m_main->m_queue.clear();
        m_main->m_currentConnection->send("\x85");
        break;
    case HoldSequence::ResetHeld:
        reset(false);
        break;
    case HoldSequence::ResetLost:
        reset(true);
        break;
    default:
        break;
    }
}

void ShopController::reset(bool positionLost)
{
    if (positionLost) forgetPosition();

    m_ownReset = true;
    m_main->grblReset();
    m_ownReset = false;
}

void ShopController::ask(Request request)
{
    // Grbl may report only when homing is over, and then a press would start
    dropJog();
    if (needsReset()) reset(true);

    m_request = request;
    m_requestTime = m_clock.elapsed();
    sendRequest();
}

void ShopController::sendRequest()
{
    // After a reset, not before its answer and the settings that follow: the
    // machine is ready for a job as soon as it is homed or unlocked
    if (m_request == NoRequest || !isSettled()) return;

    const Request request = m_request;
    m_request = NoRequest;
    if (request == HomeRequest) m_main->on_cmdHome_clicked(); else m_main->on_cmdUnlock_clicked();
}

void ShopController::continueSending()
{
    if (m_main->m_senderState == frmMain::SenderTransferring && !holdsSending())
        m_main->sendNextFileCommands();
}

void ShopController::restoreCoordinateSystem()
{
    if (m_restoreSystem.isEmpty() || m_restoreSent || m_deviceState != frmMain::DeviceIdle
            || isHoming() || !m_main->m_resetCompleted || stopping()
            || m_main->m_senderState != frmMain::SenderStopped) return;

    // Only after everything that was sent meanwhile: a line may select another
    // one, and that one stays once it is answered
    if (!m_main->m_commands.isEmpty() || !m_main->m_queue.isEmpty()) return;

    m_restoreSent = true;
    m_main->sendCommand(m_restoreSystem, -1, m_main->m_settings->showUICommands());
}

// At rest only: Grbl refuses that otherwise, and Candle would forget the settings
void ShopController::askForSize()
{
    if (!m_active || !m_sizeWanted || m_deviceState != frmMain::DeviceIdle || !isSettled() || isHoming()
            || stopping() || m_held || m_request != NoRequest || !m_restoreSystem.isEmpty()
            || (m_rawLines && m_idleReports < 2)        // its "ok" must not be taken for the answer
            || m_goTo != NotGoing || !isJogOver() || m_main->m_senderState != frmMain::SenderStopped
            || !m_main->m_commands.isEmpty() || !m_main->m_queue.isEmpty()) return;

    m_main->sendCommand("$$", -2, m_main->m_settings->showUICommands());
}

void ShopController::keepChosenSystem()
{
    if (m_restoreSystem.isEmpty()) return;

    // Its answer will not be seen any more: restore that one instead
    foreach (const CommandAttributes &ca, m_main->m_commands) {
        const QString system = systemOf(words(ca.command));
        if (!system.isEmpty()) m_restoreSystem = system;
    }
}

void ShopController::endJob()
{
    m_main->m_homing = false;
    if (!isSpindleOff()) m_spindle = SpindleOn;
    keepChosenSystem();
    m_restoreSent = false;
    m_main->m_commands.clear();
    m_main->m_queue.clear();
    m_main->m_fileCommandIndex = 0;
    cutOff();
    // The answer to a $G may have been among those cleared
    if (!m_alarmNeedsReset) m_main->m_updateParserStatus = true;

    m_main->setSenderState(frmMain::SenderStopped);
    m_main->updateControlsState();
}

void ShopController::cutOff()
{
    m_stops++;
    m_questions.endAll(ShopQuestions::Stopped);
    closeMessage();
    m_jogEnding = false;        // the jog ends with everything else
    dropJog();                  // and only a fresh press starts another

    // Scripts that wait for something, further up the stack
    foreach (const QPointer<QScriptEngine> &engine, m_engines) {
        if (engine && engine->isEvaluating() && !m_stoppedEngines.contains(engine))
            m_stoppedEngines.append(engine);
    }
}

// ---------------------------------------------------------------------------
// Classic jog buttons and keyboard control
// ---------------------------------------------------------------------------

// The rule: while the shop view is open, frmMain's jog buttons and keys send no $J,
// whatever is held (mayJog()). Opening and closing it puts the buttons up, so that a
// release changes nothing, and switches keyboard control off until the user wants it.
// Any jog under way ends then, too.
void ShopController::switchJogging()
{
    m_switches++;
    releaseJogButtons();
    m_main->m_jogVector = QVector4D();

    // Qt cannot tell whether a key is down, and X11 repeats one by letting it up and
    // down. But while it does there are key events all the time, so once there were none
    // for a while, with the keyboard here, no key can go on jogging. Counted in ticks of
    // the timer: events that wait while Candle is busy do not look like silence
    m_keysHeld = true;
    m_quietTicks = 0;
    endJog();

    if (!m_active) return;

    m_opened = true;
    // It may be off during a job, to be restored afterwards
    if (m_main->m_storedKeyboardControl) m_keyboardControl = true;
    m_main->m_storedKeyboardControl = false;
    m_main->ui->chkKeyboardControl->setChecked(false);
}

QList<QAbstractButton*> ShopController::jogButtons() const
{
    const Ui::frmMain *ui = m_main->ui;
    return { ui->cmdXMinus, ui->cmdXPlus, ui->cmdYMinus, ui->cmdYPlus, ui->cmdZMinus, ui->cmdZPlus,
        ui->cmdAMinus, ui->cmdAPlusX, ui->cmdAPlusY };
}

void ShopController::releaseJogButtons()
{
    foreach (QAbstractButton *button, jogButtons()) {
        button->setDown(false);
        // Qt would push it again when the mouse moves on it with its button down.
        // This release is not emitted, as the button is up
        QMouseEvent release(QEvent::MouseButtonRelease, QPointF(), Qt::LeftButton, Qt::NoButton, Qt::NoModifier);
        static_cast<QObject*>(button)->event(&release);
    }
}

// Ends whatever jogs, and drops the press. A Hold jog that was not let go counts as
// one that runs, whatever the reports say
void ShopController::endJog()
{
    const bool jogging = isJogUnderWay();

    dropJog();
    removeQueuedJogs();

    // A stop or a reset ends it as well
    if (!jogging || !isConnected() || !m_main->m_resetCompleted || stopping()) return;
    m_jogEnding = true;
    m_main->m_currentConnection->send("\x85");
}

void ShopController::continueEndingJog()
{
    if (!m_jogEnding || stopping()) return;

    // A jog cancel overtakes the lines that Grbl has not read yet
    m_jogEnding = isJogPending() || m_deviceState == frmMain::DeviceJog
        || m_deviceState == frmMain::DeviceUnknown;
    if (m_jogEnding) m_main->m_currentConnection->send("\x85");
}

// ---------------------------------------------------------------------------
// Jogging
// ---------------------------------------------------------------------------

// Sends the jog that was pressed, now or at a later report. Nothing is sent for a press
// that is over: jogEnd(), and all that ends a jog, take it back
void ShopController::startJog()
{
    if (!m_jogWaiting) return;
    if (!isReadyToMove() || (m_tapped && m_clock.elapsed() - m_tapTime >= TAPTIME)) {
        m_jogWaiting = false;
        return;
    }
    if (m_jogEnding || !isPlaceKnown() || isSizeChanging()) return;

    const bool hold = m_jogStep == 0;
    if (isJogOver()) {
        m_jogs = 0;         // one may have been refused since the last report
        m_jogTarget = m_position;
    } else if (hold || m_jogs == 0 || m_jogs >= MAXJOGS) {
        return;         // the end of a Hold jog, or of somebody else's, is not known
    }
    m_jogWaiting = false;
    m_tapped = false;

    double distance = m_jogStep;
    if (hold) distance = m_limits.ready() ? (m_limits.max() - m_limits.min()).length()
                                          : m_main->holdJogDistance(m_jogDirection);
    distance = m_limits.jogDistance(m_jogDirection, m_jogTarget, distance);
    if (distance < SMALLEST) return;

    QString words = "G91";
    for (int i = 0; i < 3; i++)
        if (m_jogDirection[i] != 0) words += "XYZ"[i] + number(m_jogDirection[i] * distance);
    m_holding = hold;
    m_jogs++;
    m_jogTarget += m_jogDirection * distance;
    sendJog(words, m_jogDirection, m_jogFeed);
}

// Goes to X0 Y0 when Z is up. That is seen by a report and not by the answer: Z may
// have been stopped or refused
void ShopController::continueToZero()
{
    // A report that cannot be read does not say that it is over
    if (m_goTo == NotGoing || m_deviceState == frmMain::DeviceUnknown
            || (isReadyToMove() && !isJogOver())) return;

    const bool raised = m_goTo == Raising;
    m_goTo = NotGoing;
    if (!raised || !isFree() || !isZeroKnown() || !isZeroInReach()) return;
    if (m_position.z() < m_safeHeight - 0.05) return;       // more than the smallest step of Z

    m_goTo = Crossing;
    sendJog("G90X0Y0", QVector3D(1, 1, 0), JOGSPEEDS[m_jogSpeed]);
}

void ShopController::sendJog(const QString &words, const QVector3D &direction, double feed)
{
    if (direction.z() != 0) feed = qMin(feed, ZSPEED);
    for (int i = 0; i < 3; i++) {
        const double most = m_main->m_settings->deviceSettings().value(110 + i);
        if (direction[i] != 0 && most > 0) feed = qMin(feed, most);
    }
    m_main->sendCommand("$J=G21" + words + "F" + number(feed), -3, m_main->m_settings->showUICommands());
}

// Forgets the press and the go to, and sends nothing: only for endJog(), or where no jog
// can be running
void ShopController::dropJog()
{
    m_letGo = false;
    m_tapped = false;
    m_jogWaiting = false;
    m_holding = false;
    m_goTo = NotGoing;
}

void ShopController::removeQueuedJogs()
{
    for (int i = m_main->m_queue.count() - 1; i >= 0; i--)
        if (m_main->m_queue.at(i).command.startsWith("$J", Qt::CaseInsensitive)) m_main->m_queue.removeAt(i);
}

// Afterwards there is no connection to end it with, and no reports to see it end
void ShopController::endJogBeforeClosing()
{
    endJog();

    QElapsedTimer time;
    time.start();
    while (m_jogEnding && time.elapsed() < CLOSETIME)
        qApp->processEvents(QEventLoop::ExcludeUserInputEvents | QEventLoop::WaitForMoreEvents);
}

// Which way the machine can go, from where it stands after homing
void ShopController::findDirections()
{
    if (!m_directionsWanted || !m_homed) return;

    frmSettings *settings = m_main->m_settings;
    const bool plus[3] = { settings->referenceXPlus(), settings->referenceYPlus(), settings->referenceZPlus() };
    m_directionsWanted = false;
    m_limits.learnDirections(m_position, plus);
    m_main->updateMachineBounds();
}

bool ShopController::keyboardControlLoaded(bool on)
{
    if (!m_opened) return on;

    m_keyboardControl = on;
    return false;
}

void ShopController::addNotice(const QString &text)
{
    if (!m_notice.contains(text)) m_notice = (m_notice + ' ' + text).trimmed();
}

void ShopController::forgetPosition()
{
    m_homed = false;
    m_unlocked = false;
    m_directionsWanted = false;
    if (!m_limits.isHomed()) return;
    m_limits.clearHomed();
    m_main->updateMachineBounds();
}

void ShopController::forgetOffsets(bool restore)
{
    if (m_checkMode) {
        m_coordinateSystem = m_uncheckedSystem;
        m_temporaryZero = m_uncheckedZero;
        m_checkMode = false;
    }

    // One that waits to be restored still does
    if (restore) {
        if (m_coordinateSystem != "G54") m_restoreSystem = m_coordinateSystem;
        if (m_temporaryZero) addNotice(tr("Temporary zero (G92) was cleared. Check zero before starting."));
    } else {
        m_restoreSystem.clear();
    }

    m_restoreSent = false;
    m_oldAnswers = 0;
    m_coordinateSystem = "G54";
    m_temporaryZero = false;
    m_offsetKnown = false;
    m_wrongModes = 0;
    m_toolOffset = false;
    m_deviceState = frmMain::DeviceUnknown;
    m_justReset = false;
    m_moveAnswered = false;
    m_jogAnswered = false;
    m_placeChanged = false;
    m_systemAnswered = false;
}

void ShopController::setLineTimes(const QVector<float> &times)
{
    m_lineTimes = times;
    notify();
}

// By the lines that are done and not by the clock, which also runs while the program waits
int ShopController::timeLeft(int line) const
{
    // It stays 0 for a job that never says where some axis is
    if (m_lineTimes.isEmpty() || m_lineTimes.last() <= 0) return -1;

    // The parser numbers only the lines that it reads
    const auto &rows = m_main->m_currentModel->data();
    int number = -1;
    for (int row = qMin(line, rows.count()) - 1; row >= 0 && number < 0; row--) number = rows.at(row).line;

    const float done = number < 0 ? 0 : m_lineTimes.at(qMin(number, m_lineTimes.count() - 1));
    return qRound((m_lineTimes.last() - done) * 60);
}

// Those of the open file may be from before the settings of the machine were known
void ShopController::askForTimes()
{
    if (!m_active || !isSettled() || !isProgramReadable()
            || m_main->m_senderState != frmMain::SenderStopped
            || m_main->m_updateProgramEstimatedTimeFuture.isRunning()) return;

    QVector<float> settings;
    for (int number : { 11, 100, 101, 102, 110, 111, 112, 120, 121, 122 })
        settings << m_main->m_settings->deviceSettings().value(number);
    if ((!m_lineTimes.isEmpty() && settings == m_timeSettings)
            || m_clock.elapsed() - m_timesAsked < TIMESTIME) return;

    m_timeSettings = settings;
    m_timesAsked = m_clock.elapsed();
    m_main->updateProgramEstimatedTime(*m_main->m_currentDrawer->viewParser()->getLineSegments(), true);
}

void ShopController::onTimer()
{
    const qint64 now = m_clock.elapsed();
    const ShopState::Screen before = screen();

    // Nothing is due while homing and after a limit alarm. Counted in ticks, so that the
    // time Candle itself was busy does not look like silence
    if (isHoming() || m_alarmNeedsReset) m_silentTicks = 0; else m_silentTicks++;

    // Reports may be rare, or off while a message box is open
    const bool wanted = m_hold.holdsSending() || !m_restoreSystem.isEmpty() || m_jogEnding;
    if ((wanted || isStale(2)) && isConnected() && m_main->m_resetCompleted && !isHoming()
            && now - qMax(m_statusTime, m_queryTime) >= QUERYTIME) {
        m_queryTime = now;
        m_main->m_currentConnection->send("?");
        statusAsked();
    }

    // A tick that was late says that Candle was busy, not that nothing came. So it counts
    // for no more than 200 ms, and on an overloaded computer the 2 s and 10 s that a hold
    // may take become longer by the clock
    m_holdTime += qMin<qint64>(now - m_tickTime, 2 * TIMERINTERVAL);
    m_tickTime = now;
    apply(m_hold.tick(m_holdTime));

    askForTimes();
    sendRequest();
    // The controller did not even answer the reset
    if (!m_main->m_resetCompleted && now - m_requestTime >= REQUESTTIME) m_request = NoRequest;

    if (m_keysHeld && QGuiApplication::focusWindow() && ++m_quietTicks >= QUIETTICKS) m_keysHeld = false;

    if (!m_active && !m_hold.holdsSending() && m_restoreSystem.isEmpty() && !m_keysHeld && !m_jogEnding)
        m_timer.stop();
    // Much of what the buttons wait for is only a matter of time
    if (m_active || screen() != before) notify();
}

void ShopController::onSenderStateChanged(int state)
{
    if (state == frmMain::SenderTransferring) {
        m_stopped = false;
        closeMessage();
        m_notice.clear();
        if (!m_restoreSystem.isEmpty()) {
            // Started from the classic view, too soon
            m_restoreSystem.clear();
            addNotice(tr("The coordinate system is G54 now. Check zero before starting."));
        }
    } else if (state == frmMain::SenderStopped) {
        m_held = false;
        m_lineRefused = false;
        m_mayHoldAgain = false;
        closeMessage();
    }
    notify();
}

void ShopController::notify()
{
    updateFit();
    if (m_active) emit changed(state());
}

// ---------------------------------------------------------------------------
// Whether the program fits
// ---------------------------------------------------------------------------

ShopController::FitBasis ShopController::fitBasis() const
{
    frmSettings *settings = m_main->m_settings;
    FitBasis basis;
    basis.program = m_main->m_viewParser.revision();
    basis.offset = m_workOffset;
    basis.low = m_limits.min();
    basis.high = m_limits.max();
    basis.system = m_coordinateSystem;
    if (settings->useStartCommands()) basis.commands = settings->startCommands();
    if (settings->toolChangeUseCommands()) basis.commands += "\nM6\n" + settings->toolChangeCommands();
    // What the program sets by itself does not count
    const FitNotes &notes = m_main->m_viewParser.notes();
    basis.wrongModes = notes.assumptions() & m_wrongModes;
    basis.toolOffset = notes.toolOffsetLine() && m_toolOffset;
    return basis;
}

// Not while a thread writes it, nor a heightmap's probe program
bool ShopController::isProgramReadable() const
{
    return hasProgram() && !m_main->isToolpathUpdating()
        && m_main->m_currentDrawer == m_main->m_codeDrawer;
}

// Whether m_fit is about what would happen now
bool ShopController::isFitKnown() const
{
    if (!m_active || !isSizeKnown() || !m_limits.ready() || isHoming() || !isProgramReadable()
            || m_lineRefused) return false;

    // A job that runs was checked, and nothing it may change unnoticed is left then
    if (m_main->m_senderState == frmMain::SenderStopped || m_main->m_senderState == frmMain::SenderChangingTool) {
        if (!m_offsetKnown || m_directionsWanted || !m_restoreSystem.isEmpty()) return false;

        const auto changes = [](const QString &command) {
            const QString line = words(command);
            return changesZero(line) || changesModes(line) || changesSize(line);
        };
        foreach (const CommandAttributes &ca, m_main->m_commands) if (changes(ca.command)) return false;
        foreach (const CommandQueue &cq, m_main->m_queue) if (changes(cq.command)) return false;
    }
    return m_fitBasis == fitBasis();
}

// What the program or Candle's own commands do that says nothing about where it goes
QString ShopController::whyNotChecked() const
{
    const FitNotes &notes = m_main->m_viewParser.notes();
    frmSettings *settings = m_main->m_settings;
    // As the lines are numbered in the program table. A word that is none may be long
    const auto inLine = [=](const QString &word, int line) {
        return tr("Fit not checked: %1 in line %2").arg(word == "(" ? tr("comment")
            : word == QString(QChar(0)) ? tr("character") : word.left(LONGESTWORD)).arg(line);
    };
    const auto isHarmless = [=](const QString &commands) {
        foreach (const QString &line, commands.split('\n'))
            if (!FitNotes::isHarmless(line, m_coordinateSystem)) return false;
        return true;
    };

    if (!notes.unclear().isEmpty()) return inLine(notes.unclear(), notes.unclearLine());
    if (!m_main->m_viewParser.isComplete()) return tr("Fit not checked");
    for (int i = 0; i < 6; i++) {
        const QString system = QString("G%1").arg(54 + i);
        if (notes.systemLine(i) && system != m_coordinateSystem) return inLine(system, notes.systemLine(i));
    }
    if (m_fitBasis.toolOffset) return inLine("G49", notes.toolOffsetLine());

    const int wrong = m_fitBasis.wrongModes;
    if (wrong) return tr("Fit not checked: no %1 in the file").arg(wrong & FitNotes::Metric ? "G21"
        : wrong & FitNotes::Absolute ? "G90" : "G17");

    if (settings->useStartCommands() && !isHarmless(settings->startCommands()))
        return tr("Fit not checked: start commands");
    if (notes.changesTool() && settings->toolChangeUseCommands() && !isHarmless(settings->toolChangeCommands()))
        return tr("Fit not checked: tool change commands");
    return QString();
}

void ShopController::updateFit()
{
    GcodeDrawer *drawer = m_main->m_codeDrawer;
    bool redraw = false;

    if (!isFitKnown() && m_active && isProgramReadable()
            && (m_deviceState == frmMain::DeviceIdle || m_deviceState == frmMain::DeviceJog)) {
        // Then only m_fitBasis can be old
        const FitBasis before = m_fitBasis;
        m_fitBasis = fitBasis();
        if (isFitKnown() && (m_main->m_senderState == frmMain::SenderStopped
                || m_main->m_senderState == frmMain::SenderChangingTool)) {
            m_notChecked = whyNotChecked();
            m_fit = m_notChecked.isEmpty() ? checkFit(*m_main->m_viewParser.getLineSegments(),
                m_main->m_viewParser.arcExtremes(), m_workOffset, m_limits) : FitResult();
            redraw = m_fit.outside;
        } else {
            m_fitBasis = before;
        }
    }

    const bool show = isFitKnown() && m_fit.outside;
    if (show != drawer->showOutside()) {
        drawer->setShowOutside(show);
        redraw = true;
    }
    // A thread that rebuilds the toolpath updates it by itself
    if (redraw && !m_main->isToolpathUpdating()) drawer->update();
}

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

bool ShopController::isConnected() const
{
    return m_main->m_currentConnection && m_main->m_currentConnection->isConnected();
}

bool ShopController::isHoming() const
{
    // Grbl answers nothing while homing, so its status does not tell
    return m_main->m_homing || (!m_main->m_commands.isEmpty()
        && m_main->m_commands.first().command.trimmed().compare("$H", Qt::CaseInsensitive) == 0);
}

bool ShopController::isJogPending() const
{
    foreach (const CommandAttributes &ca, m_main->m_commands)
        if (ca.command.startsWith("$J", Qt::CaseInsensitive)) return true;
    return false;
}

// By a line that is not answered yet, or since the settings were read
bool ShopController::isSizeChanging() const
{
    foreach (const CommandAttributes &ca, m_main->m_commands) if (changesSize(words(ca.command))) return true;
    foreach (const CommandQueue &cq, m_main->m_queue) if (changesSize(words(cq.command))) return true;
    return m_sizeWanted;
}

// Sent or about to be, and no report says yet that it is over
bool ShopController::isJogUnderWay() const
{
    foreach (const CommandQueue &cq, m_main->m_queue)
        if (cq.command.startsWith("$J", Qt::CaseInsensitive)) return true;
    return m_holding || m_jogEnding || m_jogAnswered || m_deviceState == frmMain::DeviceJog || isJogPending();
}

bool ShopController::isMovePending() const
{
    foreach (const CommandAttributes &ca, m_main->m_commands)
        if (mayMove(ca.command)) return true;
    return false;
}

// Nothing is left of any jog, by a report that came after its answer
bool ShopController::isJogOver() const
{
    foreach (const CommandQueue &cq, m_main->m_queue)
        if (cq.command.startsWith("$J", Qt::CaseInsensitive)) return false;
    return m_deviceState == frmMain::DeviceIdle && !m_jogAnswered && !isJogPending();
}

// Whether the screen allows jogs, zero and go to. Not in a job or while homing, not in
// an alarm, a stop or a pause, and not disconnected
bool ShopController::isReadyToMove() const
{
    // While the tool is changed the job waits for resume()
    const bool changingTool = m_main->m_senderState == frmMain::SenderChangingTool
        && m_main->m_settings->toolChangePause();
    if (!isSettled() || !m_restoreSystem.isEmpty() || m_request != NoRequest
            || (m_main->m_senderState != frmMain::SenderStopped && !changingTool)
            || (m_deviceState != frmMain::DeviceIdle && m_deviceState != frmMain::DeviceJog)) return false;

    const ShopState::Screen current = screen();
    return current == ShopState::Ready || current == ShopState::Stopped || current == ShopState::Jogging
        || current == ShopState::ChangingTool;
}

// No report came for too long, though one was due. A part of that time is asked for with
// share: 2 for a half
bool ShopController::isStale(int share) const
{
    const int limit = qMax(STALETIME, 3 * m_main->m_timerStateQuery.interval());
    return isConnected() && m_silentTicks * TIMERINTERVAL >= limit / share;
}

bool ShopController::isLoading() const
{
    return m_main->m_programLoading;
}

// Homing would come between a jog and its release. In an alarm nothing moves, and a
// reset ends everything
bool ShopController::isJogInTheWay() const
{
    return !m_alarm && m_deviceState != frmMain::DeviceAlarm && !needsReset() && isJogUnderWay();
}

bool ShopController::mayHome() const
{
    if (!m_active || isLoading() || isJogInTheWay()) return false;
    // frmMain resets the controller soon, and the request would be lost with that
    if (m_resetDue && m_clock.elapsed() - m_readyTime < SETTLETIME) return false;

    const ShopState::Screen current = screen();
    return current == ShopState::Locked || current == ShopState::Ready
        || current == ShopState::Stopped || current == ShopState::Alarm;
}

bool ShopController::mayUnlock() const
{
    return mayHome() && (screen() == ShopState::Locked || screen() == ShopState::Alarm);
}

bool ShopController::mayStart() const
{
    if (!m_active || isStale() || isLoading() || !hasProgram() || !isSettled()) return false;
    // Changed in the classic view a moment ago
    if (m_main->isToolpathUpdating()) return false;
    if (screen() != ShopState::Ready && screen() != ShopState::Stopped) return false;
    return m_deviceState == frmMain::DeviceIdle && m_restoreSystem.isEmpty() && !m_holding && isJogOver();
}

bool ShopController::mayPause() const
{
    // Grbl takes no hold in check mode, where nothing moves
    return m_active && screen() == ShopState::Cutting && m_deviceState != frmMain::DeviceCheck;
}

// Grbl takes no "~" then
bool ShopController::isDoorOpen() const
{
    return m_deviceState == frmMain::DeviceDoor1 || m_deviceState == frmMain::DeviceDoor2;
}

// Also closed again, until it is released, and while the spindle speeds up after that
bool ShopController::isAtDoor() const
{
    return isDoorOpen() || m_deviceState == frmMain::DeviceDoor0 || m_deviceState == frmMain::DeviceDoor3;
}

// Whether resume() sends no more than "~": the machine has to be let go before the job can go on,
// or during a tool change before the new tool can be zeroed
bool ShopController::onlyReleases() const
{
    return waitingLine() == TOOLCOMMANDS || m_deviceState == frmMain::DeviceDoor0
        || (m_deviceState == frmMain::DeviceHold0 && m_main->m_senderState == frmMain::SenderChangingTool);
}

// Those of the settings, and whatever else is not Candle's own question
bool ShopController::isToolCommandPending() const
{
    if (!m_main->m_queue.isEmpty()) return true;
    foreach (const CommandAttributes &ca, m_main->m_commands)
        if (!ca.command.startsWith('$')) return true;
    return false;
}

bool ShopController::mayResume() const
{
    if (!m_active || isStale() || isLoading()) return false;

    const ShopState::Screen current = screen();
    if (current != ShopState::Paused && current != ShopState::ChangingTool) return false;
    if (m_questions.current() != ShopQuestions::None || isDoorOpen()
            || m_deviceState == frmMain::DeviceDoor3) return false;

    const bool paused = m_hold.phase() == HoldSequence::Paused;

    // A jog during the tool change: Grbl refuses the program's lines until it is over
    if (!paused && m_main->m_senderState == frmMain::SenderChangingTool
            && (isJogUnderWay() || m_jogWaiting || m_goTo != NotGoing)) return false;
    if (!paused && !onlyReleases()
            && (m_main->m_senderState == frmMain::SenderPaused || m_main->m_senderState == frmMain::SenderChangingTool)) {
        // The second click of a double click does not go on with the job. And an M0 in the tool
        // change commands would not be announced any more
        return m_main->ui->cmdFilePause->isEnabled() && !isJustReleased()
            && !(m_main->m_senderState == frmMain::SenderChangingTool && isToolCommandPending());
    }
    // From here on it is "~"
    return !isJustReleased() && (!waitingLine() || isAnnounced());
}

bool ShopController::mayZero() const
{
    if (!mayStartJog() || !isFree()) return false;

    // Another coordinate system is being selected
    foreach (const CommandAttributes &ca, m_main->m_commands)
        if (!systemOf(words(ca.command)).isEmpty()) return false;
    return true;
}

bool ShopController::mayOpen() const
{
    if (!m_active || isLoading() || m_main->m_senderState != frmMain::SenderStopped) return false;

    switch (screen()) {
    case ShopState::Disconnected:
    case ShopState::Locked:
    case ShopState::Alarm:
        return true;
    case ShopState::Ready:
    case ShopState::Stopped:
        // Its dialog would cover the button that is held
        return !isJogUnderWay() && !m_jogWaiting && m_goTo == NotGoing;
    default:
        return false;
    }
}

// The table always ends with an empty row
bool ShopController::hasProgram() const
{
    return !isLoading() && m_main->m_currentModel->rowCount() > 1 && !m_main->m_heightMapMode;
}

// Whether m_position still counts, but for jogs
bool ShopController::isPlaceKnown() const
{
    if (m_placeChanged || m_directionsWanted) return false;
    foreach (const CommandAttributes &ca, m_main->m_commands)
        if (mayTravel(words(ca.command))) return false;
    foreach (const CommandQueue &cq, m_main->m_queue)
        if (mayTravel(words(cq.command))) return false;
    return true;
}

// Whether m_workOffset still counts
bool ShopController::isZeroKnown() const
{
    if (m_moveAnswered || m_systemAnswered || isMovePending()) return false;
    foreach (const CommandAttributes &ca, m_main->m_commands)
        if (!systemOf(words(ca.command)).isEmpty()) return false;
    return true;
}

bool ShopController::isZeroInReach() const
{
    if (!isSizeKnown() || !m_limits.ready()) return false;

    const QVector3D low = m_limits.min(), high = m_limits.max();
    for (int i = 0; i < 2; i++)
        if (m_workOffset[i] < low[i] + MachineLimits::CLEARANCE - ROUNDING
                || m_workOffset[i] > high[i] - MachineLimits::CLEARANCE + ROUNDING) return false;
    return true;
}

bool ShopController::isSpindleOff() const
{
    if (m_spindle != SpindleOff) return false;
    foreach (const CommandAttributes &ca, m_main->m_commands)
        if (startsSpindle(words(ca.command))) return false;
    return true;
}

bool ShopController::isSettled() const
{
    // Settings queries in the middle of a job would be refused, and Candle
    // would forget the settings
    return m_main->m_resetCompleted
        && (m_settled || m_clock.elapsed() - m_readyTime >= SETTLETIME);
}

bool ShopController::needsReset() const
{
    return m_alarmNeedsReset || m_deviceState == frmMain::DeviceSleep
        || m_clock.elapsed() - m_statusTime >= RESETTIME;
}

HoldSequence::Motion ShopController::motion() const
{
    if (isHoming()) return HoldSequence::Homing;
    if (m_alarm) return HoldSequence::Alarmed;
    // At rest after a reset
    if (m_justReset && !isMovePending() && !m_moveAnswered && !m_jogAnswered) return HoldSequence::Idle;

    switch (m_deviceState) {
    case frmMain::DeviceIdle:
        if (m_jogAnswered || isJogPending()) return HoldSequence::Jogging;
        // Idle only if nothing was sent that the report could not know of
        if (m_main->m_senderState != frmMain::SenderStopped || m_moveAnswered || isMovePending()
                || m_clock.elapsed() - m_statusTime >= FRESHTIME) return HoldSequence::Running;
        return HoldSequence::Idle;
    case frmMain::DeviceCheck:
        return HoldSequence::Idle;
    case frmMain::DeviceRun:
        return HoldSequence::Running;
    case frmMain::DeviceJog:
        return HoldSequence::Jogging;
    case frmMain::DeviceHome:
        return HoldSequence::Homing;
    case frmMain::DeviceHold0:
    case frmMain::DeviceDoor0:      // closed again
    case frmMain::DeviceDoor1:      // open
        return HoldSequence::HoldDone;
    case frmMain::DeviceHold1:
    case frmMain::DeviceDoor2:      // just opened
        return HoldSequence::HoldMoving;
    case frmMain::DeviceAlarm:
        return HoldSequence::Alarmed;
    default:
        return HoldSequence::Other;
    }
}

ShopState::Screen ShopController::screen() const
{
    if (!isConnected()) return ShopState::Disconnected;

    if (stopping() || (m_stopped && !m_main->m_resetCompleted)) return ShopState::Stopping;
    if (isHoming() || m_request == HomeRequest) return ShopState::Homing;
    if (m_alarm) return ShopState::Alarm;
    if (m_main->m_sdRun) return ShopState::RunningFromSd;

    if (m_questions.current() == ShopQuestions::Error)
        return m_deviceState == frmMain::DeviceHold0 || m_deviceState == frmMain::DeviceDoor0
            || m_deviceState == frmMain::DeviceDoor1 ? ShopState::Paused : ShopState::Pausing;
    if (m_hold.phase() == HoldSequence::Pausing) return ShopState::Pausing;
    if (m_hold.phase() == HoldSequence::Paused) return ShopState::Paused;

    switch (m_deviceState) {
    case frmMain::DeviceHold1:
        return ShopState::Pausing;
    case frmMain::DeviceHold0:
    case frmMain::DeviceQueue:
    case frmMain::DeviceDoor0:
    case frmMain::DeviceDoor1:
    case frmMain::DeviceDoor2:
    case frmMain::DeviceDoor3:
        return ShopState::Paused;
    case frmMain::DeviceJog:
        return ShopState::Jogging;
    default:
        break;
    }

    if (m_main->m_senderState == frmMain::SenderChangingTool
            || m_questions.current() == ShopQuestions::ToolCommands) return ShopState::ChangingTool;
    if (m_main->m_senderState == frmMain::SenderPaused) return ShopState::Paused;
    if (m_main->m_senderState != frmMain::SenderStopped) return ShopState::Cutting;

    if (m_deviceState == frmMain::DeviceRun) return ShopState::Cutting;
    if (m_deviceState == frmMain::DeviceAlarm || m_deviceState == frmMain::DeviceSleep
            || (m_main->m_settings->homingEnabled() && !m_homed && !m_unlocked)) return ShopState::Locked;

    // Not ready for a new job yet
    if (m_stopped && (!isSettled() || !m_restoreSystem.isEmpty())) return ShopState::Stopping;

    return m_stopped ? ShopState::Stopped : ShopState::Ready;
}

ShopState ShopController::state() const
{
    const Ui::frmMain *ui = m_main->ui;
    ShopState s;

    s.screen = screen();
    s.work = QVector3D(m_main->toMetric(ui->txtWPosX->value()), m_main->toMetric(ui->txtWPosY->value()),
        m_main->toMetric(ui->txtWPosZ->value()));
    s.machine = QVector3D(m_main->toMetric(ui->txtMPosX->value()), m_main->toMetric(ui->txtMPosY->value()),
        m_main->toMetric(ui->txtMPosZ->value()));
    s.homed = m_homed;
    s.unlocked = m_unlocked;
    s.sizeKnown = isSizeKnown();
    s.limitsKnown = isSizeKnown() && m_limits.ready();
    s.zeroInReach = isZeroInReach();
    if (!isLoading() && !s.limitsKnown && !isHoming()) {
        MachineLimits limits = m_limits;
        if (!isSizeKnown()) limits.setTravel(QVector3D());
        s.fit = fitText(FitResult(), limits);
    } else if (isFitKnown()) {
        s.fit = m_notChecked.isEmpty() ? fitText(m_fit, m_limits) : m_notChecked;
        s.fitProblem = m_fit.checked && !m_fit.fits;
    } else if (m_lineRefused) {
        s.fit = tr("Fit not checked: a line was refused");
    }
    s.jogStep = m_step;
    s.jogSpeed = m_jogSpeed;
    s.alarm = m_alarm;
    s.panel = panel();
    s.errors = m_errors;
    if (s.panel == ShopState::WaitingPanel) {
        s.waitingLine = waitingLine();
        s.waitingComment = waitingComment(s.waitingLine);
    }
    if (s.panel == ShopState::WaitingPanel || s.panel == ShopState::ToolChangePanel) {
        s.spindleTurns = m_spindleTurns;
        s.spindleMayTurn = m_spindle != SpindleOff;
        s.spindleReturns = isAtDoor() && m_spindle == SpindleOn;
    }
    s.mayWaitAgain = m_mayHoldAgain;
    s.changingTool = isChangingTool();
    s.doorOpen = isDoorOpen();
    s.held = isAtDoor() || m_deviceState == frmMain::DeviceHold0 || m_deviceState == frmMain::DeviceHold1;
    s.onlyReleases = onlyReleases();
    s.leftRunning = m_leftRunning;
    s.messageTitle = m_messageTitle;
    s.messageText = m_messageText;
    s.job = m_main->m_senderState != frmMain::SenderStopped;
    s.notice = m_notice;
    if (m_dropped) s.notice = (tr("The file was not opened: it was aborted.") + ' ' + m_notice).trimmed();
    s.coordinateSystem = m_restoreSystem.isEmpty() ? m_coordinateSystem : m_restoreSystem;

    s.stale = isStale();
    s.loading = isLoading();
    s.hasProgram = hasProgram();
    s.lines = s.loading ? 0 : qMax(0, m_main->m_currentModel->rowCount() - 1);
    s.file = QFileInfo(m_main->m_programFileName).fileName();
    if (m_main->m_senderState != frmMain::SenderStopped || m_stopped)
        s.line = qMin(s.lines, m_main->m_fileProcessedCommandIndex + 1);

    s.elapsed = ui->glwVisualizer->spendTime();
    s.remaining = timeLeft(s.line);
    s.feedOverride = ui->slbFeedOverride->currentValue();
    s.spindleOverride = ui->slbSpindleOverride->currentValue();

    s.mayHome = mayHome();
    s.mayUnlock = mayUnlock();
    s.mayStart = mayStart();
    s.mayPause = mayPause();
    s.mayResume = mayResume();
    s.mayStop = mayStop();
    s.mayJog = mayStartJog();
    s.mayZero = mayZero();
    s.mayGoToXY0 = mayGoToXY0();
    s.mayRaiseZ = mayRaiseZ();
    s.mayOverride = mayOverride();
    s.mayOpen = mayOpen();
    s.maySkip = maySkip();

    return s;
}
