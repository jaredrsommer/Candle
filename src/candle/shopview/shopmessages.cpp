// This file is a part of "Candle" application.

// The part of ShopController that says and asks things, in place of message boxes

#include <QRegularExpression>

#include "../frmmain.h"
#include "shopcontroller.h"

namespace {

const int NOHOLDTIME = 2000;        // without a report of the hold that was sent: there is none
// After "~" and after an M0 was announced. A second click, or one that was meant for
// something else, comes sooner
const int READTIME = 1000;
const int PASSTIME = 100;           // for Grbl to act on "~": in one pass it reports before that
const int LOSTTIME = 10000;         // a "?" without an answer for so long gets none
const int COMMENTLINES = 3;
const int LONGESTCOMMENT = 220;
const int LONGESTPIECE = 30;        // of a word that has to be broken

// What Grbl reads of a line: a comment ends at the first bracket
QString codeOf(const QString &line)
{
    QString code;
    bool comment = false;

    foreach (const QChar &c, line) {
        if (comment) comment = c != ')';
        else if (c == ';') break;
        else if (c == '(') comment = true;
        else if (!c.isSpace()) code += c.toUpper();
    }
    return code;
}

// What somebody reads in it: brackets may be nested
QString commentOf(const QString &line)
{
    QString comment;
    int depth = 0;

    for (int i = 0; i < line.length(); i++) {
        const QChar c = line[i];
        if (!depth && c == ';') return (comment + ' ' + line.mid(i + 1)).simplified();
        if (c == ')' && depth && !--depth) comment += ' ';
        if (depth) comment += c;
        if (c == '(') depth++;
    }
    return comment.simplified();
}

}

ShopController::ErrorChoice ShopController::askError(const QString &text)
{
    m_errors = text;
    m_errorTime = m_clock.elapsed();
    m_mayHoldAgain = true;      // the hold for it may be from before an M0
    const int answer = m_questions.ask(ShopQuestions::Error, [=] { notify(); });
    notify();
    if (answer == SkipAndResume || answer == SkipOnly) return ErrorChoice(answer);
    return answer == ShopQuestions::ViewSwitched ? ViewSwitched : StopJob;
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

    // Only a hold needs a release. And the one of an M0 is not for this: the operator was not
    // told of it yet. If a move is held in front of it, the release after that is for the move
    const HoldSequence::Motion now = motion();
    const bool release = (now == HoldSequence::HoldDone || now == HoldSequence::Other) && !waitingLine();

    if (release) released();
    m_questions.answer(ShopQuestions::Error, release ? SkipAndResume : SkipOnly);
    notify();
}

bool ShopController::isAskingAboutError() const
{
    return m_active && m_questions.current() == ShopQuestions::Error;
}

// "~" is sent now. The last report said "Hold", which is over then
void ShopController::released()
{
    m_deviceState = frmMain::DeviceRun;
    m_releaseTime = m_clock.elapsed();
    m_mayHoldAgain = false;
    m_announced = 0;
}

void ShopController::statusAsked()
{
    const qint64 now = m_clock.elapsed();

    while (!m_queries.isEmpty() && now - m_queries.first() >= LOSTTIME) m_queries.removeFirst();
    m_queries << now;
}

// Whether the last report may be from before that, however late the answers are. What it says
// of a hold is not true any more, and another release could pass an M0 that is reached meanwhile
bool ShopController::isJustReleased() const
{
    return m_releaseTime >= 0 && (m_clock.elapsed() - m_releaseTime < READTIME
        || m_answeredQuery < m_releaseTime + PASSTIME);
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
    // Nor while the door is open
    if (isDoorOpen() || m_deviceState == frmMain::DeviceDoor3) return false;

    // Grbl takes no "~" while the machine brakes. In check mode it takes no hold. And without
    // one for long, it was released by something else
    return m_deviceState == frmMain::DeviceHold0 || m_deviceState == frmMain::DeviceCheck
        || m_deviceState == frmMain::DeviceDoor0
        || (m_clock.elapsed() - m_errorTime >= NOHOLDTIME
            && m_deviceState != frmMain::DeviceHold1 && m_deviceState != frmMain::DeviceUnknown);
}

// The line whose M0 or M1 holds the machine, or 0. Grbl answers such a line only when it is
// released. Until then it reads no line, so nothing can be jogged or set to zero.
// Also when something else holds it in front of that line: the release may pass both
int ShopController::waitingLine() const
{
    static const QRegularExpression stop("M0*[01](?!\\d)");

    if ((m_deviceState != frmMain::DeviceHold0 && m_deviceState != frmMain::DeviceDoor0)
            || m_main->m_senderState == frmMain::SenderStopped || m_main->m_commands.isEmpty()) return 0;

    const CommandAttributes &first = m_main->m_commands.first();
    if (!codeOf(first.command).contains(stop)) return 0;
    if (first.tableIndex > -1) return first.tableIndex + 1;
    // Of the tool change commands of the settings
    return m_main->m_senderState == frmMain::SenderChangingTool ? TOOLCOMMANDS : 0;
}

// For every report
void ShopController::announce()
{
    const int line = m_active && panel() == ShopState::WaitingPanel ? waitingLine() : 0;

    if (line != m_announced) m_announceTime = m_clock.elapsed();
    m_announced = line;
}

// Whether the panel names the M0 for long enough to be read
bool ShopController::isAnnounced() const
{
    return m_announced == waitingLine() && m_clock.elapsed() - m_announceTime >= READTIME;
}

// What the program says about its M0: on that line, or else on those directly before it
QString ShopController::waitingComment(int line) const
{
    const auto text = [=](int row) {
        return m_main->m_currentModel->data(m_main->m_currentModel->index(row, 1)).toString();
    };

    QStringList comments(commentOf(line == TOOLCOMMANDS ? m_main->m_commands.first().command : text(line - 1)));
    if (comments.first().isEmpty() && line > 0) {
        comments.clear();
        for (int row = line - 2; row >= 0 && comments.count() <= COMMENTLINES; row--) {
            // Of a nested one, Grbl still sees the last bracket
            const QString comment = commentOf(text(row));
            if (comment.isEmpty() || !codeOf(text(row)).remove(')').isEmpty()) break;
            comments.prepend(comment);
        }
        if (comments.count() > COMMENTLINES) {
            comments.removeFirst();
            comments.first().prepend(QString(QChar(0x2026)) + ' ');
        }
    }

    QString all = comments.join('\n');
    if (all.length() > LONGESTCOMMENT) all = all.left(LONGESTCOMMENT).trimmed() + QChar(0x2026);
    // Labels break lines only between words
    static const QRegularExpression piece(QString("(\\S{%1})(?=\\S)").arg(LONGESTPIECE));
    return all.replace(piece, QString("\\1") + QChar(0x200b));
}

ShopState::Panel ShopController::panel() const
{
    const ShopState::Screen current = screen();

    if (current == ShopState::Alarm) return ShopState::AlarmPanel;
    if (m_questions.current() == ShopQuestions::Error) return ShopState::ErrorPanel;
    if (m_questions.current() == ShopQuestions::ToolCommands) return ShopState::ToolCommandsPanel;
    if (current == ShopState::Paused && waitingLine() && !isJustReleased()) return ShopState::WaitingPanel;
    // Also during a jog
    if (isChangingTool() && m_main->m_settings->toolChangePause()) return ShopState::ToolChangePanel;
    return m_messageTitle.isEmpty() ? ShopState::NoPanel : ShopState::MessagePanel;
}

// After an M6 and until resume, whatever moves meanwhile
bool ShopController::isChangingTool() const
{
    if (m_main->m_senderState != frmMain::SenderChangingTool) return false;

    switch (screen()) {
    case ShopState::ChangingTool:
    case ShopState::Jogging:
    case ShopState::Pausing:
    case ShopState::Paused:
        return true;
    default:
        return false;
    }
}
