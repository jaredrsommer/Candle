// This file is a part of "Candle" application.

#include "shoppanel.h"

#include <QHBoxLayout>
#include <QLabel>
#include <QPushButton>
#include <QRegularExpression>
#include <QStyle>

#include "alarmtext.h"
#include "shopbuttons.h"

namespace {

const int BUTTONHEIGHT = 46;
const int SHOWNERRORS = 3;
const int LONGESTLINE = 40;         // characters of a program line

}

ShopPanel::ShopPanel(QWidget *parent) : QFrame(parent)
{
    setObjectName("shopPanel");

    m_title = new QLabel;
    m_title->setObjectName("shopPanelTitle");
    m_text = new QLabel;
    m_text->setObjectName("shopPanelText");
    m_spindle = new QLabel;
    m_spindle->setObjectName("shopPanelSpindle");
    foreach (QLabel *label, QList<QLabel*>() << m_title << m_spindle << m_text) {
        label->setTextFormat(Qt::PlainText);
        label->setWordWrap(true);
    }
    // Beside the left edge a wrapped one gets a width that hides its second line
    m_spindle->setWordWrap(false);

    QHBoxLayout *row = new QHBoxLayout;
    row->setSpacing(12);
    const auto add = [=](QPushButton *button, const char *name) {
        button->setObjectName(name);
        button->setFixedHeight(BUTTONHEIGHT);
        row->addWidget(button);
        return button;
    };
    m_console = add(new QPushButton(tr("Show console")), "shopPanelConsole");
    m_skip = add(new MachineButton(QString()), "shopPanelSkip");
    m_stop = add(new QPushButton(tr("Stop")), "shopPanelStop");
    m_home = add(new MachineButton(tr("Home")), "shopPanelHome");
    m_unlock = add(new MachineButton(tr("Unlock without homing")), "shopPanelUnlock");
    m_send = add(new MachineButton(tr("Send the commands")), "shopPanelSend");
    m_dontSend = add(new MachineButton(tr("Go on without them")), "shopPanelDontSend");
    m_close = add(new QPushButton(tr("OK")), "shopPanelClose");
    row->addStretch(1);

    QVBoxLayout *column = new QVBoxLayout(this);
    column->setContentsMargins(20, 16, 20, 16);
    column->setSpacing(10);
    column->addWidget(m_title);
    column->addWidget(m_spindle, 0, Qt::AlignLeft);
    column->addWidget(m_text);
    column->addLayout(row);

    connect(m_console, &QPushButton::clicked, this, &ShopPanel::consoleClicked);
    connect(m_skip, &QPushButton::clicked, this, &ShopPanel::skipClicked);
    connect(m_stop, &QPushButton::clicked, this, &ShopPanel::stopClicked);
    connect(m_home, &QPushButton::clicked, this, &ShopPanel::homeClicked);
    connect(m_unlock, &QPushButton::clicked, this, &ShopPanel::unlockClicked);
    connect(m_send, &QPushButton::clicked, this, [=] { emit toolCommandsAnswered(true); });
    connect(m_dontSend, &QPushButton::clicked, this, [=] { emit toolCommandsAnswered(false); });
    connect(m_close, &QPushButton::clicked, this, &ShopPanel::messageClosed);
    hide();
}

bool ShopPanel::setState(const ShopState &state)
{
    QString title, text, spindle;

    switch (state.panel) {
    case ShopState::NoPanel:
        break;
    case ShopState::AlarmPanel:
        title = tr("Alarm %1").arg(state.alarm);
        text = alarmText(state.alarm);
        break;
    case ShopState::ErrorPanel:
        showErrors(state, title, text);
        break;
    case ShopState::ToolCommandsPanel:
        title = tr("The program asks for a tool change.");
        text = tr("Send the tool change commands of the settings?");
        break;
    case ShopState::ToolChangePanel:
        title = tr("Change the tool.");
        text = tr("Jog and zero work meanwhile. Zero Z for the new tool, then press Resume.");
        if (state.doorOpen)
            text = tr("The door holds the machine: no jog and no zero. Close the door first.");
        else if (state.held)
            text = tr("The machine is held: no jog and no zero. Press Resume to release it. The job still waits "
                "then: zero Z for the new tool, and press Resume again.");
        break;
    case ShopState::WaitingPanel:
        title = state.waitingLine > 0 ? tr("The program waits for you at line %1.").arg(state.waitingLine)
            : tr("The tool change commands wait for you.");
        text = tr("Press Resume to go on. Until then the controller takes no jog and no zero.");
        if (state.mayWaitAgain) text += '\n' + tr("If the machine was held on the way here, it finishes that first and waits here again.");
        if (!state.waitingComment.isEmpty()) text.prepend(state.waitingComment + "\n\n");
        break;
    case ShopState::MessagePanel:
        title = state.messageTitle;
        text = state.messageText;
        break;
    }

    // Above the text, where the comment of an M0 may say that it is off
    if (state.panel == ShopState::WaitingPanel || state.panel == ShopState::ToolChangePanel) {
        if (state.spindleTurns) spindle = tr("The spindle is on.");
        else if (state.spindleReturns) spindle = tr("The spindle starts again with Resume.");
        else if (state.spindleMayTurn) spindle = tr("The spindle may be on.");
    }

    const bool changed = m_panel != state.panel || m_title->text() != title || m_text->text() != text
        || m_spindle->text() != spindle;

    if (m_panel != state.panel) {
        m_panel = state.panel;
        m_console->setVisible(m_panel == ShopState::ErrorPanel);
        m_skip->setVisible(m_panel == ShopState::ErrorPanel);
        m_stop->setVisible(m_panel == ShopState::ErrorPanel);
        m_home->setVisible(m_panel == ShopState::AlarmPanel);
        m_unlock->setVisible(m_panel == ShopState::AlarmPanel);
        m_send->setVisible(m_panel == ShopState::ToolCommandsPanel);
        m_dontSend->setVisible(m_panel == ShopState::ToolCommandsPanel);
        m_close->setVisible(m_panel == ShopState::MessagePanel);

        setProperty("fault", m_panel == ShopState::AlarmPanel || m_panel == ShopState::ErrorPanel);
        foreach (QWidget *widget, findChildren<QWidget*>() << this) {
            style()->unpolish(widget);
            style()->polish(widget);
        }
    }
    if (changed) {
        m_title->setText(title);
        m_text->setText(text);
        m_spindle->setText(spindle);
        m_spindle->setVisible(!spindle.isEmpty());
    }
    m_skip->setEnabled(state.maySkip);
    m_stop->setEnabled(state.mayStop);
    m_home->setEnabled(state.mayHome);
    m_unlock->setEnabled(state.mayUnlock);
    return changed;
}

// Of lines like "5: G5 X5 Y5 < error:20"
void ShopPanel::showErrors(const ShopState &state, QString &title, QString &text)
{
    static const QRegularExpression parts("^(\\d+): (.*) < (?:.*; )?(error:?\\s*(\\d*).*)$",
        QRegularExpression::CaseInsensitiveOption);

    QStringList lines, numbers;
    foreach (const QString &line, state.errors.split('\n', Qt::SkipEmptyParts)) {
        const QRegularExpressionMatch match = parts.match(line);
        if (!match.hasMatch()) {
            lines << line;
            continue;
        }
        QString command = match.captured(2).simplified();
        if (command.length() > LONGESTLINE) command = command.left(LONGESTLINE) + QChar(0x2026);
        const QString meaning = errorText(match.captured(4).toInt());
        lines << command + '\n' + match.captured(3) + (meaning.isEmpty() ? QString() : ", " + meaning);
        numbers << match.captured(1);
    }

    const int count = lines.count();
    if (count == 1 && !numbers.isEmpty()) {
        title = tr("The controller rejected line %1.").arg(numbers.first());
    } else {
        title = tr("The controller rejected %1 lines.").arg(count);
        for (int i = 0; i < count && numbers.count() == count; i++)
            lines[i].prepend(tr("Line %1:").arg(numbers.at(i)) + ' ');
    }
    if (count > SHOWNERRORS) {
        lines = lines.mid(0, SHOWNERRORS);
        lines << tr("And %1 more: see the console.").arg(count - SHOWNERRORS);
    }
    text = lines.join('\n') + '\n' + tr("The machine is holding.");

    const QString skip = count == 1 ? tr("Skip line and resume") : tr("Skip lines and resume");
    if (m_skip->text() != skip) m_skip->setText(skip);
}
