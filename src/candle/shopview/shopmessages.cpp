// This file is a part of "Candle" application.

// The part of ShopController that says and asks things, in place of message boxes

#include <QRegularExpression>

#include "../frmmain.h"
#include "../parser/gcodepreprocessorutils.h"
#include "shopcontroller.h"

ShopController::ErrorChoice ShopController::askError(const QString &text)
{
    m_errors = text;
    m_errorReports = 0;
    const int answer = m_questions.ask(ShopQuestions::Error, [=] { notify(); });
    notify();
    return answer == SkipAndResume ? SkipAndResume : answer == ShopQuestions::ViewSwitched ? ViewSwitched : StopJob;
}

bool ShopController::askToolCommands()
{
    const int answer = m_questions.ask(ShopQuestions::ToolCommands, [=] { notify(); });
    notify();
    return answer == 1;
}

void ShopController::setErrors(const QString &text)
{
    m_errors = text;
    notify();
}

void ShopController::skipError()
{
    if (!maySkip()) return;

    // The last report said "Hold", which is over now
    if (m_deviceState == frmMain::DeviceHold0) m_deviceState = frmMain::DeviceRun;
    m_questions.answer(ShopQuestions::Error, SkipAndResume);
    notify();
}

void ShopController::answerToolCommands(bool send)
{
    if (m_questions.current() != ShopQuestions::ToolCommands) return;

    m_questions.answer(ShopQuestions::ToolCommands, send ? 1 : 2);
    notify();
}

void ShopController::jobDone(const QTime &elapsed)
{
    showMessage(tr("Job done."), tr("Time elapsed: %1").arg(elapsed.toString("hh:mm:ss")));
}

void ShopController::showMessage(const QString &title, const QString &text)
{
    m_messageTitle = title;
    m_messageText = text;
    notify();
}

void ShopController::closeMessage()
{
    m_messageTitle.clear();
    m_messageText.clear();
}

bool ShopController::mayClose()
{
    if (m_main->m_programLoading) return false;
    if (m_main->m_senderState == frmMain::SenderStopped && !stopping()) return true;

    showMessage(tr("A job is running."), tr("Press Stop before you close Candle."));
    return false;
}

bool ShopController::maySkip() const
{
    if (!m_active || isStale() || stopping() || m_questions.current() != ShopQuestions::Error) return false;

    // Grbl takes no "~" while the machine brakes. In check mode it takes no hold. And two
    // reports without one: it was released by something else
    return m_deviceState == frmMain::DeviceHold0 || m_deviceState == frmMain::DeviceCheck
        || (m_errorReports > 1 && m_deviceState != frmMain::DeviceHold1 && m_deviceState != frmMain::DeviceUnknown);
}

// The line whose M0 or M1 holds the machine, or 0. Grbl answers such a line only when it is
// released. Until then it reads no line, so nothing can be jogged or set to zero
int ShopController::waitingLine() const
{
    static const QRegularExpression stop("M0*[01](?!\\d)");

    if (m_deviceState != frmMain::DeviceHold0 || m_hold.phase() != HoldSequence::None
            || m_main->m_senderState == frmMain::SenderStopped || m_main->m_commands.isEmpty()) return 0;

    const CommandAttributes &first = m_main->m_commands.first();
    const QString command = GcodePreprocessorUtils::removeComment(first.command).toUpper().remove(' ');
    return first.tableIndex > -1 && command.contains(stop) ? first.tableIndex + 1 : 0;
}

ShopState::Panel ShopController::panel() const
{
    const ShopState::Screen current = screen();

    if (current == ShopState::Alarm) return ShopState::AlarmPanel;
    if (m_questions.current() == ShopQuestions::Error) return ShopState::ErrorPanel;
    if (m_questions.current() == ShopQuestions::ToolCommands) return ShopState::ToolCommandsPanel;
    if (!m_messageTitle.isEmpty()) return ShopState::MessagePanel;
    if (current == ShopState::Paused && waitingLine()) return ShopState::WaitingPanel;
    if (current == ShopState::ChangingTool && m_main->m_settings->toolChangePause()) return ShopState::ToolChangePanel;
    return ShopState::NoPanel;
}
