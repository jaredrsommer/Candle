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
const int SETTINGSTIME = 900;       // frmMain asks for the settings 1 s after a reset
const int SETTLETIME = 3000;        // and gets no answer if it takes longer than this

const quint32 KEYUPTIME = 20;       // a key that was up for less has not been let go
const int FOCUSTIME = 600;          // a key that is down repeats within this time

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

ShopController::ShopController(frmMain *mainWindow) :
    QObject(mainWindow),
    m_main(mainWindow),
    m_focusTime(LONGAGO),
    m_resetTime(LONGAGO),
    m_readyTime(LONGAGO)
{
    m_clock.start();
    m_timer.setInterval(TIMERINTERVAL);

    connect(&m_timer, &QTimer::timeout, this, &ShopController::onTimer);
    connect(m_main, &frmMain::senderStateChanged, this, &ShopController::onSenderStateChanged);
    connect(m_main, &frmMain::statusReceived, this, &ShopController::notify);
}

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

void ShopController::setActive(bool active)
{
    if (m_active == active) return;

    m_active = active;
    if (active) {
        // The classic view goes on waiting for answers after an alarm
        if (m_alarm && !m_main->m_reseting) endJob();
        ownJog();
        m_timer.start();
    } else {
        m_request = NoRequest;
        disownJog();
    }

    notify();
}

void ShopController::home()
{
    if (!m_active) return;

    switch (screen()) {
    case ShopState::Locked:
    case ShopState::Ready:
    case ShopState::Stopped:
    case ShopState::Alarm:
        break;
    default:
        return;
    }

    ask(HomeRequest);
    notify();
}

void ShopController::unlock()
{
    if (!m_active || (screen() != ShopState::Locked && screen() != ShopState::Alarm)) return;

    ask(UnlockRequest);
    notify();
}

void ShopController::start()
{
    if (!m_active || !state().hasProgram || !isSettled()) return;
    if (screen() != ShopState::Ready && screen() != ShopState::Stopped) return;
    if (m_deviceState != frmMain::DeviceIdle || !m_restoreSystem.isEmpty()) return;

    m_main->on_cmdFileSend_clicked();
    notify();
}

void ShopController::pause()
{
    // Grbl takes no hold in check mode, where nothing moves
    if (!m_active || screen() != ShopState::Cutting || m_deviceState == frmMain::DeviceCheck) return;

    m_held = true;
    apply(m_hold.pause(m_clock.elapsed()));
    notify();
}

void ShopController::resume()
{
    if (!m_active) return;

    const ShopState::Screen current = screen();
    if (current != ShopState::Paused && current != ShopState::ChangingTool) return;

    if (m_hold.phase() == HoldSequence::Paused) {
        apply(m_hold.resume());
        // The last report said "Hold", which is over now
        m_deviceState = frmMain::DeviceRun;
        continueSending();
    } else if (m_main->m_senderState == frmMain::SenderPaused
            || m_main->m_senderState == frmMain::SenderChangingTool) {
        // Paused in the classic view, or by M6
        if (m_main->ui->cmdFilePause->isEnabled()) m_main->ui->cmdFilePause->click();
    } else {
        // Held by something else
        apply(HoldSequence::SendResume);
    }
    notify();
}

void ShopController::stop()
{
    if (!m_active || !isConnected()) return;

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

        apply(m_hold.stop(now, m_clock.elapsed()));
    }

    m_timer.start();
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
    m_resetTime = m_clock.elapsed();
}

void ShopController::connectionChanged()
{
    m_hold.clear();
    m_held = false;
    m_request = NoRequest;
    m_stopped = false;
    m_alarm = 0;
    m_alarmNeedsReset = false;

    // Opening the port resets most controllers, so after a lost connection the
    // coordinate system has to be restored as after a reset
    forgetPosition();
    forgetOffsets(m_active);
    if (!m_active) m_notice.clear();
    m_spindle = SpindleUnknown;

    // Settings are asked for in a second, reset or not
    m_settled = false;
    m_readyTime = m_clock.elapsed();

    // What was under way cannot go on over a new connection
    if (m_active) endJob();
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
    return !stopping() || command == "\x18";
}

void ShopController::runtimeCommandSent(const QString &command)
{
    // A whole line sent this way is in no list of commands
    static const QRegularExpression line("[A-Za-z$]");
    if (!command.contains(line)) return;

    m_rawLines = true;
    m_spindle = SpindleUnknown;
    m_moveAnswered = true;
    m_idleReports = 0;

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
        keyChanged(static_cast<QKeyEvent*>(event));
    } else if (event->type() == QEvent::MouseButtonPress || event->type() == QEvent::MouseButtonDblClick
            || event->type() == QEvent::MouseMove || event->type() == QEvent::MouseButtonRelease) {
        m_byKey = false;
    }

    // The first fresh press after the shop view is one for the classic view
    if (event->type() == QEvent::MouseButtonPress
            ? static_cast<QMouseEvent*>(event)->button() == Qt::LeftButton
            : event->type() == QEvent::ShortcutOverride && m_freshKey) {
        m_mayBeDown = false;
        if (!m_active) disownJog();
    }

    if (m_ownsJog && m_jogDirections.contains(obj)) {
        // Only the left mouse button pushes a button
        switch (event->type()) {
        case QEvent::MouseButtonPress:
        case QEvent::MouseButtonDblClick:
            if (static_cast<QMouseEvent*>(event)->button() == Qt::LeftButton) m_mouseStops = m_jogStops;
            break;
        case QEvent::MouseMove:
            // Off the button and back on would press it again, which is no fresh
            // press once its jog was stopped
            if ((static_cast<QMouseEvent*>(event)->buttons() & Qt::LeftButton)
                    && m_mouseStops != m_jogStops) return true;
            break;
        case QEvent::MouseButtonRelease:
            if (static_cast<QMouseEvent*>(event)->button() == Qt::LeftButton) m_heldButtons.remove(obj);
            break;
        case QEvent::EnabledChange:
        case QEvent::Hide:
            if (m_heldButtons.contains(obj) && (event->type() == QEvent::Hide
                    || !static_cast<QWidget*>(obj)->isEnabled())) releaseJogButtons();
            break;
        default:
            break;
        }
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

    m_deviceState = m_main->m_deviceStatuses.key(name.match(line).captured(1), frmMain::DeviceUnknown);
    m_statusTime = m_clock.elapsed();
    m_idleReports = m_deviceState == frmMain::DeviceIdle ? m_idleReports + 1 : 0;
    m_justReset = false;
    m_moveAnswered = false;
    m_jogAnswered = false;
    // A speed of 0 does not say that it is off
    if (line.contains(spindle) && m_spindle == SpindleOff) m_spindle = SpindleOn;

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
    const HoldSequence::Action action = m_hold.status(motion(), m_statusTime);
    apply(action);

    if (before != HoldSequence::None && m_hold.phase() == HoldSequence::None
            && action == HoldSequence::Nothing) {
        if (before == HoldSequence::Stopping) {
            if (m_resetAfterJog) reset(false); else cutOff();
        } else {
            continueSending();      // released, but not by resume()
        }
    }

    continueEndingJog();
    if (!m_active) disownJog();
    restoreCoordinateSystem();
}

void ShopController::answerLine(bool ok)
{
    if (m_main->m_commands.isEmpty() || !m_main->m_resetCompleted) return;

    static const QRegularExpression temporaryZero("G92(\\.[123])?(?!\\d)");
    static const QRegularExpression programEnd("M(0*2|30)(?!\\d)");
    static const QRegularExpression spindleOff("^[^(]*M0*(5|2|30)(?!\\d)");

    const QString command = words(m_main->m_commands.first().command);

    if (command.startsWith('$')) {
        if (command == "$#" && m_clock.elapsed() - m_readyTime >= SETTINGSTIME) m_settled = true;
        if (!ok) return;

        if (command.startsWith("$J")) {
            m_jogAnswered = true;
        } else if (command == "$H") {
            m_homed = true;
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
        m_coordinateSystem = system;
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
    if (command.contains('M') && command.contains(programEnd)) m_coordinateSystem = "G54";
}

void ShopController::infoLine(const QString &line)
{
    static const QRegularExpression system("\\bG5[4-9]\\b(?!\\.)");
    static const QRegularExpression offset("^\\[G92:([^\\]]*)");
    static const QRegularExpression spindleOn("\\bM[34]\\b");
    static const QRegularExpression spindleOff("\\bM5\\b");

    if (line.startsWith("[GC:")) {
        const QRegularExpressionMatch match = system.match(line);
        if (match.hasMatch() && m_main->m_resetCompleted) m_coordinateSystem = match.captured(0);
        if (line.contains(spindleOn)) m_spindle = SpindleOn;
        else if (line.contains(spindleOff) && !m_rawLines) m_spindle = SpindleOff;
    } else if (line.startsWith("[G92:")) {
        m_temporaryZero = false;
        foreach (const QString &value, offset.match(line).captured(1).split(','))
            if (value.toDouble() != 0) m_temporaryZero = true;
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
    m_jogStops++;

    // The jog ends with everything else
    m_jogButtons.clear();
    m_jogEnding = false;
    m_stepWaits = false;
    m_releasedButton = nullptr;
    if (m_ownsJog) m_main->m_jogVector = QVector4D();

    // Scripts that wait for something, further up the stack
    foreach (const QPointer<QScriptEngine> &engine, m_engines) {
        if (engine && engine->isEvaluating() && !m_stoppedEngines.contains(engine))
            m_stoppedEngines.append(engine);
    }
}

// ---------------------------------------------------------------------------
// Jog buttons
// ---------------------------------------------------------------------------

// The rule: while the controller owns the jog buttons, a $J goes out only in the
// direction that the buttons in m_jogButtons add up to, and not while a stop or
// the end of a jog is under way. A button gets into m_jogButtons only when it is
// pressed afresh, and it leaves with its release, any stop, and whatever may hide
// the release. frmMain asks right before it sends, however it got there.
bool ShopController::mayJog(const QVector4D &direction) const
{
    if (!m_ownsJog) return true;

    return !m_jogEnding && !stopping() && m_main->m_resetCompleted
        && !direction.isNull() && direction == heldDirection();
}

QVector4D ShopController::heldDirection() const
{
    QVector4D direction;
    foreach (QObject *button, m_jogButtons) direction += m_jogDirections[button];
    return direction;
}

void ShopController::watchJogButtons()
{
    const Ui::frmMain *ui = m_main->ui;
    m_jogDirections = {
        { ui->cmdXMinus, QVector4D(-1, 0, 0, 0) }, { ui->cmdXPlus, QVector4D(1, 0, 0, 0) },
        { ui->cmdYMinus, QVector4D(0, -1, 0, 0) }, { ui->cmdYPlus, QVector4D(0, 1, 0, 0) },
        { ui->cmdZMinus, QVector4D(0, 0, -1, 0) }, { ui->cmdZPlus, QVector4D(0, 0, 1, 0) },
        { ui->cmdAMinus, QVector4D(0, 0, 0, -1) },
        { ui->cmdAPlusX, QVector4D(0, 0, 0, 1) }, { ui->cmdAPlusY, QVector4D(0, 0, 0, 1) } };

    // These come after frmMain's own handlers, and from keys as well
    foreach (QObject *object, m_jogDirections.keys()) {
        QAbstractButton *button = static_cast<QAbstractButton*>(object);
        connect(button, &QAbstractButton::pressed, this, [=]() { jogButtonChanged(button, true); });
        connect(button, &QAbstractButton::released, this, [=]() { jogButtonChanged(button, false); });
        button->installEventFilter(this);
    }
    connect(ui->cmdStop, &QAbstractButton::clicked, this, &ShopController::endJog);

    // From here on a key may go up without Candle being told
    connect(qApp, &QGuiApplication::focusWindowChanged, this, &ShopController::onFocusWindowChanged);
    connect(ui->chkKeyboardControl, &QAbstractButton::toggled, this, [=](bool checked) {
        if (!checked) releaseJogButtons();
    });
}

void ShopController::ownJog()
{
    if (m_ownsJog) return;

    // For the scripts, too. It has to come before frmMain's filter, which turns
    // keys into jogs, and the last one installed comes first
    qApp->installEventFilter(this);

    // A button that is down already has to be pressed again
    m_ownsJog = true;
    if (!m_main->m_jogVector.isNull()) endJog();
}

void ShopController::disownJog()
{
    // The classic view subtracts a button when it is released, so not before
    // those are up that it would not have added. Nor would it know a held key
    if (!m_ownsJog || !m_heldButtons.isEmpty() || m_mayBeDown || m_jogEnding || stopping()) return;

    m_ownsJog = false;
    m_main->m_jogVector = QVector4D();
}

void ShopController::keyChanged(const QKeyEvent *event)
{
    const quint32 key = event->nativeScanCode() ? event->nativeScanCode() : quint32(event->key());
    const quint32 time = quint32(event->timestamp());

    m_byKey = true;
    if (event->type() == QEvent::KeyRelease) m_keyUps[key] = time;
    m_keyUp = m_keyUps.value(key);

    // X11 repeats a held key by letting it up and down at the same time, and Qt
    // does not always notice. The times are the server's, so they tell however
    // late the events come. A key that was held while the window got the keyboard
    // may even repeat without going up
    m_freshKey = !event->isAutoRepeat()
        && !(m_keyUps.contains(key) && time - m_keyUp < KEYUPTIME)
        && m_clock.elapsed() - m_focusTime >= FOCUSTIME;
}

void ShopController::jogButtonChanged(QAbstractButton *button, bool pressed)
{
    if (pressed) m_heldButtons.insert(button); else m_heldButtons.remove(button);
    if (!m_ownsJog) return;

    bool changed;
    if (pressed && m_byKey && !m_freshKey) {
        // Held all the time: it goes on if it was not stopped
        changed = false;
        if (button == m_releasedButton && m_keyUp == m_releasedTime) m_jogButtons.insert(button);
    } else if (pressed) {
        // As in the classic view the buttons of the A axis have to be visible
        changed = button->isEnabled() && (!m_jogDirections[button].w() || button->isVisible());
        if (changed) m_jogButtons.insert(button);
    } else {
        changed = m_jogButtons.remove(button);
        m_releasedButton = changed && m_byKey ? button : nullptr;
        m_releasedTime = m_keyUp;
        if (m_byKey) m_mayBeDown = true;
    }

    // Whatever frmMain's handler has made of it
    m_main->m_jogVector = heldDirection();

    if (changed) jogStep();
    if (!m_active) disownJog();
}

void ShopController::jogStep()
{
    m_stepWaits = m_jogEnding;
    m_main->jogStep();
}

void ShopController::endJog()
{
    if (!m_ownsJog) return;

    m_jogStops++;
    m_jogButtons.clear();
    m_main->m_jogVector = QVector4D();
    m_stepWaits = false;
    m_releasedButton = nullptr;

    for (int i = m_main->m_queue.count() - 1; i >= 0; i--)
        if (m_main->m_queue.at(i).command.startsWith("$J", Qt::CaseInsensitive)) m_main->m_queue.removeAt(i);

    if (!isConnected() || !m_main->m_resetCompleted || stopping()) return;
    m_jogEnding = true;
    m_main->m_currentConnection->send("\x85");
}

void ShopController::releaseJogButtons()
{
    const bool jogging = !m_jogButtons.isEmpty();
    if (!m_ownsJog) return;

    // Or the next press of the same key would be taken for a repeated one
    foreach (QObject *button, m_heldButtons) static_cast<QAbstractButton*>(button)->setDown(false);
    if (!m_heldButtons.isEmpty()) m_mayBeDown = true;
    m_heldButtons.clear();
    m_releasedButton = nullptr;
    if (jogging) endJog();
}

void ShopController::continueEndingJog()
{
    if (!m_jogEnding || stopping()) return;

    // A jog cancel overtakes the lines that Grbl has not read yet
    if (isJogPending() || m_deviceState == frmMain::DeviceJog) {
        m_main->m_currentConnection->send("\x85");
        return;
    }

    m_jogEnding = false;
    if (m_stepWaits && !m_jogButtons.isEmpty()) jogStep();
    m_stepWaits = false;
}

void ShopController::onFocusWindowChanged(QWindow *window)
{
    // Not when it comes back: the click that does it may be on a jog button
    if (window == m_main->ui->cmdXPlus->window()->windowHandle()) m_focusTime = m_clock.elapsed();
    else releaseJogButtons();
}

void ShopController::addNotice(const QString &text)
{
    if (!m_notice.contains(text)) m_notice = (m_notice + ' ' + text).trimmed();
}

void ShopController::forgetPosition()
{
    m_homed = false;
    m_unlocked = false;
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
    m_coordinateSystem = "G54";
    m_temporaryZero = false;
    m_deviceState = frmMain::DeviceUnknown;
    m_justReset = false;
    m_moveAnswered = false;
    m_jogAnswered = false;
}

void ShopController::onTimer()
{
    const qint64 now = m_clock.elapsed();
    const ShopState::Screen before = screen();

    // Reports may be rare, or off while a message box is open
    if ((m_hold.holdsSending() || !m_restoreSystem.isEmpty()) && isConnected()
            && m_main->m_resetCompleted && !isHoming()
            && now - qMax(m_statusTime, m_queryTime) >= QUERYTIME) {
        m_queryTime = now;
        m_main->m_currentConnection->send("?");
    }

    apply(m_hold.tick(now));

    sendRequest();
    // The controller did not even answer the reset
    if (!m_main->m_resetCompleted && now - m_requestTime >= REQUESTTIME) m_request = NoRequest;

    if (!m_active && !m_hold.holdsSending() && m_restoreSystem.isEmpty()) m_timer.stop();
    if (screen() != before) notify();
}

void ShopController::onSenderStateChanged(int state)
{
    if (state == frmMain::SenderTransferring) {
        m_stopped = false;
        m_notice.clear();
        if (!m_restoreSystem.isEmpty()) {
            // Started from the classic view, too soon
            m_restoreSystem.clear();
            addNotice(tr("The coordinate system is G54 now. Check zero before starting."));
        }
    } else if (state == frmMain::SenderStopped) {
        m_held = false;
    }
    notify();
}

void ShopController::notify()
{
    if (m_active) emit changed(state());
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

bool ShopController::isMovePending() const
{
    foreach (const CommandAttributes &ca, m_main->m_commands)
        if (mayMove(ca.command)) return true;
    return false;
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
        return HoldSequence::HoldDone;
    case frmMain::DeviceHold1:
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

    if (m_main->m_senderState == frmMain::SenderChangingTool) return ShopState::ChangingTool;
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
    s.alarm = m_alarm;
    s.notice = m_notice;
    s.coordinateSystem = m_restoreSystem.isEmpty() ? m_coordinateSystem : m_restoreSystem;

    // The table always ends with an empty row
    s.lines = qMax(0, m_main->m_currentModel->rowCount() - 1);
    s.hasProgram = s.lines > 0 && !m_main->m_heightMapMode;
    s.file = QFileInfo(m_main->m_programFileName).fileName();
    if (m_main->m_senderState != frmMain::SenderStopped || m_stopped)
        s.line = qMin(s.lines, m_main->m_fileProcessedCommandIndex + 1);

    s.elapsed = ui->glwVisualizer->spendTime();
    s.remaining = QTime(0, 0).addSecs(qMax(0, s.elapsed.secsTo(ui->glwVisualizer->estimatedTime())));
    s.feedOverride = ui->slbFeedOverride->currentValue();
    s.spindleOverride = ui->slbSpindleOverride->currentValue();

    return s;
}
