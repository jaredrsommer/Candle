// This file is a part of "Candle" application.

#include "shopview.h"

#include <QAction>
#include <QApplication>
#include <QButtonGroup>
#include <QDockWidget>
#include <QFile>
#include <QFontDatabase>
#include <QGridLayout>
#include <QLabel>
#include <QPainter>
#include <QPaintEvent>
#include <QLocale>
#include <QPlainTextEdit>
#include <QProgressBar>
#include <QScrollBar>
#include <QStyle>
#include <QTimer>

#include "../widgets/glwidget.h"
#include "shopbuttons.h"
#include "shopcontroller.h"
#include "shoppanel.h"

namespace {

const char AXES[] = "XYZ";
const double STEPS[] = { 0.01, 0.1, 1, 10, 0 };
const char *const STEPNAMES[] = { "001", "01", "1", "10", "Hold" };
const int PROGRESSSTEPS = 1000;

const QColor BACKGROUND(0x20, 0x27, 0x2d);

const int WIDE = 1280;              // below this the left column is narrower
const int HIGH = 800;               // and below this its rows are lower
const int LOW = 768;                // and below this everything around the jog buttons
const int CONSOLEWIDTH = 520;
const int GAP = 8;

const QChar MINUS(0x2212);

QString position(double mm)
{
    QString text = QString::number(mm, 'f', 3);
    if (text == "-0.000") text = "0.000";
    return text.replace('-', MINUS);
}

QString duration(int seconds)
{
    const int minutes = qRound(seconds / 60.0);
    if (minutes < 1) return ShopView::tr("under 1 min");
    if (minutes < 60) return ShopView::tr("%1 min").arg(minutes);
    return ShopView::tr("%1 h %2 min").arg(minutes / 60).arg(minutes % 60, 2, 10, QChar('0'));
}

QLabel *label(const QString &name, const QString &text = QString())
{
    QLabel *label = new QLabel(text);
    label->setObjectName(name);
    label->setTextFormat(Qt::PlainText);
    return label;
}

// Without a width it takes what is left
template <class Button>
Button *button(const QString &name, const QString &text, int height, int width = 0)
{
    Button *button = new Button(text);
    button->setObjectName(name);
    button->setFixedHeight(height);
    if (width) button->setFixedWidth(width);
    else button->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Fixed);
    return button;
}

QLayout *plain(QLayout *layout, int spacing)
{
    layout->setContentsMargins(0, 0, 0, 0);
    layout->setSpacing(spacing);
    return layout;
}

// These are called with every report, and most of the time nothing is new: a widget
// that is painted costs the whole window
void setText(QLabel *label, const QString &text)
{
    if (label->text() != text) label->setText(text);
}

void setText(QAbstractButton *button, const QString &text)
{
    if (button->text() != text) button->setText(text);
}

// A property that shopview.qss looks at
void mark(QWidget *widget, const char *name, const QVariant &value)
{
    if (widget->property(name) == value) return;

    widget->setProperty(name, value);
    widget->style()->unpolish(widget);
    widget->style()->polish(widget);
}

// A file name of any length
class FileLabel : public QLabel
{
public:
    FileLabel()
    {
        setSizePolicy(QSizePolicy::Preferred, QSizePolicy::Preferred);
        setMinimumWidth(80);
    }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter painter(this);
        painter.setPen(palette().color(QPalette::WindowText));
        painter.drawText(rect(), Qt::AlignVCenter | Qt::AlignLeft,
            fontMetrics().elidedText(text(), Qt::ElideMiddle, width()));
    }
};

}

ShopView::ShopView(QWidget *parent) : QWidget(parent)
{
    static const bool fonts = QFontDatabase::addApplicationFont(":/fonts/B612-Regular.ttf") >= 0
        && QFontDatabase::addApplicationFont(":/fonts/B612-Bold.ttf") >= 0;
    if (!fonts) qWarning("ShopView: the B612 font could not be loaded");

    setObjectName("shopView");
    // Nothing of the classic view shows through, so Qt need not paint it
    setAttribute(Qt::WA_OpaquePaintEvent);

    QFile style(":/styles/shopview.qss");
    if (style.open(QFile::ReadOnly)) setStyleSheet(style.readAll());

    m_grid = new QGridLayout(this);
    plain(m_grid, 0);
    m_grid->addWidget(createHeader(), 0, 0, 1, 2);
    m_grid->addWidget(createLeft(), 1, 0);
    m_grid->addWidget(createRight(), 1, 1);
    m_grid->addWidget(createFooter(), 2, 0, 1, 2);
    m_grid->setColumnStretch(1, 1);
    m_grid->setRowStretch(1, 1);

    parent->installEventFilter(this);
    connect(qApp, &QApplication::focusChanged, this, &ShopView::onFocusChanged);

    hide();
    setState(ShopState());
}

void ShopView::setController(ShopController *controller)
{
    m_controller = controller;

    connect(controller, &ShopController::changed, this, &ShopView::setState);
    connect(m_stop, &QPushButton::clicked, controller, &ShopController::stop);
    connect(m_unlock, &QPushButton::clicked, controller, &ShopController::unlock);
    connect(m_raiseZ, &QPushButton::clicked, controller, &ShopController::raiseZ);
    connect(m_goXY, &QPushButton::clicked, controller, &ShopController::goToXY0);
    connect(m_zeroXY, &QPushButton::clicked, controller, [=] { controller->zero("X0 Y0"); });
    for (int i = 0; i < 3; i++)
        connect(m_zero[i], &QPushButton::clicked, controller, [=] { controller->zero(AXES[i] + QString("0")); });

    for (int i = 0; i < m_jog.count(); i++) {
        QVector3D direction;
        direction[i / 2] = i % 2 ? -1 : 1;
        connect(m_jog.at(i), &QPushButton::pressed, controller, [=] { controller->jogStart(direction); });
        connect(static_cast<JogButton*>(m_jog.at(i)), &JogButton::ended, controller, &ShopController::jogEnd);
        connect(m_jog.at(i), &QPushButton::clicked, controller, &ShopController::jogTapped);
    }

    for (int i = 0; i < 5; i++)
        connect(m_steps->button(i), &QPushButton::clicked, controller, [=] { controller->setStep(STEPS[i]); });
    for (int i = 0; i < 3; i++)
        connect(m_speeds->button(i), &QPushButton::clicked, controller, [=] { controller->setJogSpeed(i); });

    connect(m_feedMinus, &QPushButton::clicked, controller, [=] { controller->changeFeedOverride(-10); });
    connect(m_feedPlus, &QPushButton::clicked, controller, [=] { controller->changeFeedOverride(10); });
    connect(m_spindleMinus, &QPushButton::clicked, controller, [=] { controller->changeSpindleOverride(-10); });
    connect(m_spindlePlus, &QPushButton::clicked, controller, [=] { controller->changeSpindleOverride(10); });

    connect(m_panel, &ShopPanel::consoleClicked, this, [=] { m_consoleButton->setChecked(true); });
    connect(m_panel, &ShopPanel::skipClicked, controller, &ShopController::skipError);
    connect(m_panel, &ShopPanel::stopClicked, controller, &ShopController::stop);
    connect(m_panel, &ShopPanel::homeClicked, controller, &ShopController::home);
    connect(m_panel, &ShopPanel::unlockClicked, controller, &ShopController::unlock);
    connect(m_panel, &ShopPanel::toolCommandsAnswered, controller, &ShopController::answerToolCommands);
    connect(m_panel, &ShopPanel::messageClosed, controller, &ShopController::closeMessage);

    setState(controller->state());
}

void ShopView::takeVisualizer(GLWidget *visualizer)
{
    m_visualizer = visualizer;
    m_viewFrame->layout()->addWidget(visualizer);
    visualizer->show();
}

void ShopView::takeConsole(QWidget *console)
{
    m_consoleFrame->layout()->addWidget(console);
    console->show();
}

// ---------------------------------------------------------------------------
// Building
// ---------------------------------------------------------------------------

QWidget *ShopView::createHeader()
{
    QWidget *header = new QWidget;
    header->setObjectName("shopHeader");
    header->setFixedHeight(56);

    m_stateText = label("shopState");
    m_stateText->setMinimumWidth(104);
    m_file = new FileLabel;
    m_file->setObjectName("shopFile");
    m_system = label("shopSystem");
    m_fit = label("shopFit");
    m_consoleButton = new QPushButton(tr("Console"));
    m_consoleButton->setObjectName("shopConsole");
    m_consoleButton->setCheckable(true);
    m_classic = new QPushButton(tr("Classic view"));
    m_classic->setObjectName("shopClassic");
    foreach (QPushButton *button, QList<QPushButton*>() << m_consoleButton << m_classic) button->setFixedHeight(44);

    connect(m_consoleButton, &QPushButton::toggled, this, [=](bool on) {
        placeOverView();
        m_consoleFrame->setVisible(on);
        m_consoleFrame->raise();
    });
    connect(m_classic, &QPushButton::clicked, this, &ShopView::classicClicked);

    QHBoxLayout *row = new QHBoxLayout(header);
    row->setContentsMargins(20, 0, 20, 0);
    row->setSpacing(20);
    row->addWidget(m_stateText);
    row->addWidget(m_file);
    row->addWidget(m_system);
    row->addWidget(m_fit, 0, Qt::AlignVCenter);
    row->addStretch(1);
    row->addWidget(m_consoleButton);
    row->addWidget(m_classic);
    return header;
}

QLayout *ShopView::createAxis(int axis)
{
    const QString name(AXES[axis]);

    m_axes[axis] = new QWidget;
    m_axes[axis]->setProperty("axisRow", true);
    QLabel *letter = label("shopAxis" + name, name);
    letter->setProperty("axis", name);
    letter->setFixedWidth(34);
    m_work[axis] = label("shopWork" + name);
    m_work[axis]->setProperty("digits", true);
    m_work[axis]->setAlignment(Qt::AlignRight | Qt::AlignVCenter);
    m_zero[axis] = button<MachineButton>("shopZero" + name, tr("Zero %1").arg(name), 52, 104);
    // The digits do not move when it goes
    QSizePolicy policy = m_zero[axis]->sizePolicy();
    policy.setRetainSizeWhenHidden(true);
    m_zero[axis]->setSizePolicy(policy);

    QHBoxLayout *row = new QHBoxLayout(m_axes[axis]);
    plain(row, 0);
    row->addWidget(letter);
    row->addWidget(m_work[axis], 1);
    row->addSpacing(20);
    row->addWidget(m_zero[axis]);
    return row;
}

QLayout *ShopView::createJogPad()
{
    static const struct { const char *name; int row, column; } places[] = {
        { "XPlus", 1, 2 }, { "XMinus", 1, 0 }, { "YPlus", 0, 1 }, { "YMinus", 2, 1 },
        { "ZPlus", 0, 4 }, { "ZMinus", 2, 4 }
    };

    QGridLayout *pad = new QGridLayout;
    plain(pad, 8);
    for (int i = 0; i < 6; i++) {
        const QString axis(AXES[i / 2]);
        JogButton *jog = new JogButton(axis + (i % 2 ? MINUS : QChar('+')));
        jog->setObjectName(QString("shopJog") + places[i].name);
        jog->setProperty("axis", axis);
        jog->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Ignored);
        jog->setMinimumHeight(44);
        pad->addWidget(jog, places[i].row, places[i].column);
        m_jog << jog;
    }
    foreach (int column, QList<int>() << 0 << 1 << 2 << 4) pad->setColumnStretch(column, 1);
    pad->setColumnMinimumWidth(3, 6);       // 14 with a gap of 8 more at the other side
    for (int row = 0; row < 3; row++) pad->setRowStretch(row, 1);
    return pad;
}

QWidget *ShopView::createLeft()
{
    QWidget *left = new QWidget;
    left->setObjectName("shopLeft");

    QVBoxLayout *column = new QVBoxLayout(left);
    column->setContentsMargins(20, 12, 20, 14);
    column->setSpacing(0);
    for (int axis = 0; axis < 3; axis++) {
        createAxis(axis);
        column->addWidget(m_axes[axis]);
    }
    m_setup = createSetup();
    m_cutting = createCutting();
    m_cutting->hide();
    column->addWidget(m_setup, 1);
    column->addWidget(m_cutting, 1);
    return left;
}

QWidget *ShopView::createCutting()
{
    QWidget *cutting = new QWidget;

    m_bigPercent = label("shopBigPercent");
    m_timeLeft = label("shopTimeLeft");
    m_line = label("shopLine");

    QVBoxLayout *column = new QVBoxLayout(cutting);
    plain(column, 10);
    column->addStretch(1);
    column->addWidget(m_bigPercent);
    column->addWidget(m_timeLeft);
    column->addWidget(m_line);
    column->addStretch(1);
    return cutting;
}

QWidget *ShopView::createSetup()
{
    QWidget *setup = new QWidget;
    QVBoxLayout *column = new QVBoxLayout(setup);
    plain(column, 0);

    m_zeroXY = button<MachineButton>("shopZeroXY", tr("Zero X and Y"), 48);
    m_goXY = button<MachineButton>("shopGoXY", tr("Go to X0 Y0"), 48);
    QHBoxLayout *two = new QHBoxLayout;
    plain(two, 8);
    two->addWidget(m_zeroXY);
    two->addWidget(m_goXY);
    for (QSpacerItem *&gap : m_gaps) gap = new QSpacerItem(0, 0);
    column->addSpacerItem(m_gaps[0]);
    column->addLayout(two);

    column->addSpacerItem(m_gaps[1]);
    column->addLayout(createJogPad(), 1);
    column->addSpacerItem(m_gaps[2]);

    const QString stepTexts[] = { "0.01", "0.1", "1", "10", tr("Hold") };
    m_steps = new QButtonGroup(this);
    QHBoxLayout *steps = new QHBoxLayout;
    plain(steps, 6);
    for (int i = 0; i < 5; i++) {
        QPushButton *step = button<QPushButton>(QString("shopStep") + STEPNAMES[i], stepTexts[i], 44);
        step->setCheckable(true);
        m_steps->addButton(step, i);
        steps->addWidget(step);
    }
    column->addLayout(steps);
    column->addSpacing(6);

    const QString speedTexts[] = { tr("Slow"), tr("Medium"), tr("Fast") };
    const char *const speedNames[] = { "shopSpeedSlow", "shopSpeedMedium", "shopSpeedFast" };
    m_speeds = new QButtonGroup(this);
    QHBoxLayout *speeds = new QHBoxLayout;
    plain(speeds, 6);
    for (int i = 0; i < 3; i++) {
        QPushButton *speed = button<QPushButton>(speedNames[i], speedTexts[i], 44);
        speed->setCheckable(true);
        m_speeds->addButton(speed, i);
        speeds->addWidget(speed);
    }
    column->addLayout(speeds);
    return setup;
}

QLayout *ShopView::createOverride(const QString &title, const QString &name, QLabel *&value,
    QPushButton *&minus, QPushButton *&plus)
{
    value = label(name);
    value->setProperty("override", true);
    minus = button<MachineButton>(name + "Minus", MINUS, 48, 52);
    plus = button<MachineButton>(name + "Plus", "+", 48, 52);
    minus->setProperty("sign", true);
    plus->setProperty("sign", true);

    QHBoxLayout *row = new QHBoxLayout;
    plain(row, 8);
    row->addWidget(label(name + "Title", title));
    row->addStretch(1);
    row->addWidget(value);
    row->addSpacing(8);
    row->addWidget(minus);
    row->addWidget(plus);
    return row;
}

QWidget *ShopView::createRight()
{
    QWidget *right = new QWidget;
    right->setObjectName("shopRight");

    m_notice = label("shopNotice");
    m_notice->setWordWrap(true);
    m_notice->hide();

    m_viewFrame = new QWidget;
    m_viewFrame->setObjectName("shopViewFrame");
    plain(new QVBoxLayout(m_viewFrame), 0);
    m_viewFrame->installEventFilter(this);

    m_consoleFrame = new QFrame(right);
    m_consoleFrame->setObjectName("shopConsoleFrame");
    (new QVBoxLayout(m_consoleFrame))->setContentsMargins(12, 12, 12, 12);
    m_consoleFrame->hide();
    m_panel = new ShopPanel(right);

    QHBoxLayout *overrides = new QHBoxLayout;
    plain(overrides, 20);
    overrides->addLayout(createOverride(tr("Feed"), "shopFeed", m_feed, m_feedMinus, m_feedPlus), 1);
    overrides->addLayout(createOverride(tr("Spindle"), "shopSpindle", m_spindle, m_spindleMinus, m_spindlePlus), 1);

    QVBoxLayout *column = new QVBoxLayout(right);
    column->setContentsMargins(0, 18, 20, 14);
    column->setSpacing(14);
    column->addWidget(m_notice);
    column->addWidget(m_viewFrame, 1);
    column->addLayout(overrides);
    return right;
}

QWidget *ShopView::createFooter()
{
    QWidget *footer = new QWidget;
    footer->setObjectName("shopFooter");

    m_percent = label("shopPercent");
    m_percent->setFixedWidth(96);
    m_progress = new QProgressBar;
    m_progress->setObjectName("shopProgress");
    m_progress->setRange(0, PROGRESSSTEPS);
    m_progress->setTextVisible(false);
    m_progress->setFixedHeight(18);
    m_time = label("shopTime");

    QHBoxLayout *progress = new QHBoxLayout;
    plain(progress, 18);
    progress->addWidget(m_percent);
    progress->addWidget(m_progress, 1);
    progress->addWidget(m_time);

    const int height = 66;              // see placeColumns()
    m_open = button<QPushButton>("shopOpen", tr("Open file"), height, 150);
    m_main = button<MachineButton>("shopMain", QString(), height);
    m_unlock = button<MachineButton>("shopUnlock", tr("Unlock without homing"), height, 230);
    m_raiseZ = button<MachineButton>("shopRaiseZ", tr("Raise Z"), height, 150);
    m_stop = button<QPushButton>("shopStop", tr("Stop"), height, 190);

    connect(m_open, &QPushButton::clicked, this, &ShopView::openClicked);
    connect(m_main, &QPushButton::pressed, this, [=] { m_pushedAction = m_action; });
    connect(m_main, &QPushButton::clicked, this, &ShopView::onMainClicked);

    QHBoxLayout *buttons = new QHBoxLayout;
    plain(buttons, 14);
    buttons->addWidget(m_open);
    buttons->addWidget(m_main, 1);
    buttons->addWidget(m_unlock);
    buttons->addWidget(m_raiseZ);
    buttons->addWidget(m_stop);

    QVBoxLayout *column = new QVBoxLayout(footer);
    m_footer = column;
    column->addLayout(progress);
    column->addLayout(buttons);
    return footer;
}

// ---------------------------------------------------------------------------
// Showing
// ---------------------------------------------------------------------------

void ShopView::setState(const ShopState &state)
{
    m_state = state;

    setText(m_file, state.file.isEmpty() ? tr("No file open") : state.file);
    setText(m_system, state.coordinateSystem == "G54" ? QString() : state.coordinateSystem);
    setText(m_fit, state.fit);
    mark(m_fit, "fault", state.fitProblem);

    // Not while it stops: what is there then stays
    if (state.screen != ShopState::Stopping) {
        const bool cutting = state.job && !state.changingTool && (state.screen == ShopState::Cutting
            || state.screen == ShopState::Pausing || state.screen == ShopState::Paused);
        m_setup->setVisible(!cutting);
        m_cutting->setVisible(cutting);
        for (int i = 0; i < 3; i++) m_zero[i]->setVisible(!cutting);
    }

    // Positions that are not known to be true any more are dimmed
    const bool old = state.stale || state.screen == ShopState::Disconnected;
    for (int i = 0; i < 3; i++) {
        setText(m_work[i], position(state.work[i]));
        mark(m_work[i], "old", old);
        m_zero[i]->setEnabled(state.mayZero);
    }
    m_zeroXY->setEnabled(state.mayZero);
    m_goXY->setEnabled(state.mayGoToXY0);
    m_goXY->setToolTip(!state.limitsKnown ? tr("Home the machine first")
        : !state.zeroInReach ? tr("X0 Y0 is outside the machine's travel") : QString());

    foreach (QPushButton *jog, m_jog) jog->setEnabled(state.mayJog);
    foreach (QAbstractButton *choice, m_steps->buttons() + m_speeds->buttons()) choice->setEnabled(state.mayJog);
    for (int i = 0; i < 5; i++)
        if (qFuzzyCompare(1 + STEPS[i], 1 + state.jogStep)) m_steps->button(i)->setChecked(true);
    m_speeds->button(state.jogSpeed)->setChecked(true);

    setText(m_feed, QString("%1%").arg(state.feedOverride));
    setText(m_spindle, QString("%1%").arg(state.spindleOverride));
    foreach (QPushButton *button, QList<QPushButton*>() << m_feedMinus << m_feedPlus << m_spindleMinus << m_spindlePlus)
        button->setEnabled(state.mayOverride);

    showMain(state);
    showNotice(state);
    showProgress(state);
    const bool resized = m_panel->setState(state);
    if (resized || m_panel->isHidden() != (state.panel == ShopState::NoPanel)) {
        m_panel->setVisible(state.panel != ShopState::NoPanel);
        placeOverView();
        m_panel->raise();
    }

    m_open->setEnabled(state.mayOpen);
    m_stop->setEnabled(state.mayStop);
    m_classic->setEnabled(!state.loading);

    // The end of a stop does not wait for the picture
    if (m_visualizer) m_visualizer->setHurried(state.screen == ShopState::Stopping);
}

void ShopView::showMain(const ShopState &state)
{
    QString text, main;
    bool enabled = false;

    m_action = NoAction;
    switch (state.screen) {
    case ShopState::Disconnected:
        text = main = tr("Not connected");
        break;
    case ShopState::Locked:
    case ShopState::Homing:
    case ShopState::Alarm:
        text = state.screen == ShopState::Locked ? tr("Locked")
            : state.screen == ShopState::Homing ? tr("Homing") : tr("Alarm");
        main = tr("Home");
        m_action = HomeAction;
        enabled = state.mayHome;
        break;
    case ShopState::Ready:
    case ShopState::Jogging:
    case ShopState::Stopping:
    case ShopState::Stopped:
        text = state.screen == ShopState::Ready ? tr("Ready")
            : state.screen == ShopState::Jogging ? tr("Moving")
            : state.screen == ShopState::Stopping ? tr("Stopping") : tr("Stopped");
        // It only warns: who starts it may know better
        main = state.fitProblem ? tr("Start anyway") : tr("Start");
        m_action = state.fitProblem ? StartAnywayAction : StartAction;
        enabled = state.mayStart;
        if (state.changingTool) {
            main = tr("Resume");
            m_action = ResumeAction;
            enabled = state.mayResume;
        }
        break;
    case ShopState::Cutting:
    case ShopState::RunningFromSd:
        text = tr("Cutting");
        main = tr("Pause");
        m_action = PauseAction;
        enabled = state.mayPause;
        break;
    case ShopState::Pausing:
    case ShopState::Paused:
    case ShopState::ChangingTool:
        text = state.screen == ShopState::Pausing ? tr("Pausing")
            : state.screen == ShopState::Paused ? tr("Paused") : tr("Changing tool");
        if (state.changingTool) text = tr("Changing tool");
        if (state.panel == ShopState::ErrorPanel) text = tr("Error");
        if (state.waitingLine) text = tr("Waiting");
        if (state.doorOpen) text = tr("Door open");
        main = tr("Resume");
        // A press that began before the M0 was announced does not pass it
        m_action = state.waitingLine ? GoOnAction : state.onlyReleases ? ReleaseAction : ResumeAction;
        enabled = state.mayResume;
        break;
    }
    if (state.loading) text = tr("Opening file");
    if (state.stale) text = tr("No answer");

    setText(m_stateText, text);
    setText(m_main, main);
    mark(m_main, "anyway", m_action == StartAnywayAction);
    m_main->setEnabled(enabled);
    mark(m_stateText, "fault", state.screen == ShopState::Alarm || state.stale
        || state.panel == ShopState::ErrorPanel);

    // Hidden only after the others are shown, or the focus would leave the row
    m_unlock->setVisible(state.screen == ShopState::Locked);
    m_unlock->setEnabled(state.mayUnlock);
    m_raiseZ->setVisible(state.screen == ShopState::Stopped);
    m_raiseZ->setEnabled(state.mayRaiseZ);
}

void ShopView::showNotice(const ShopState &state)
{
    QStringList texts;
    if (state.stale) texts << tr("The machine does not answer. What is shown here may be old.");
    if (state.leftRunning) texts << tr("The connection was lost while the machine worked. It may go on, and "
        "the spindle may still turn: use the switch of the machine.");
    if (!state.notice.isEmpty()) texts << state.notice;

    mark(m_notice, "fault", state.stale || state.leftRunning);
    setText(m_notice, texts.join('\n'));
    m_notice->setVisible(!texts.isEmpty());
}

void ShopView::showProgress(const ShopState &state)
{
    const double done = state.lines > 0 ? double(state.line) / state.lines : 0;

    setText(m_percent, QString("%1%").arg(int(done * 100)));
    const int step = int(done * PROGRESSSTEPS);
    if (m_progress->value() != step) {
        // It paints itself at once, of which only parts reached the screen in a long job
        m_progress->setValue(step);
        m_progress->update();
    }
    setText(m_bigPercent, m_percent->text());
    const int elapsed = QTime(0, 0).secsTo(state.elapsed);
    const bool known = state.remaining >= 0;
    setText(m_timeLeft, known ? tr("%1 left").arg(duration(state.remaining)) : QString());
    setText(m_line, tr("Line %1 of %2").arg(QLocale().toString(state.line), QLocale().toString(state.lines)));
    if (!state.hasProgram) setText(m_time, QString());
    else if (state.line == 0) setText(m_time, known ? tr("About %1").arg(duration(state.remaining)) : QString());
    else if (known) setText(m_time, tr("%1 done, %2 left").arg(duration(elapsed), duration(state.remaining)));
    else setText(m_time, tr("%1 done").arg(duration(elapsed)));
}

void ShopView::onMainClicked()
{
    // The machine went on while the button was down: it was meant for what it said then
    if (m_action != m_pushedAction || !m_controller) return;

    switch (m_action) {
    case HomeAction: m_controller->home(); break;
    case StartAction:
    case StartAnywayAction: m_controller->start(); break;
    case PauseAction: m_controller->pause(); break;
    case ResumeAction:
    case GoOnAction:
    case ReleaseAction: m_controller->resume(); break;
    case NoAction: break;
    }
}

// ---------------------------------------------------------------------------
// Place and focus
// ---------------------------------------------------------------------------

void ShopView::placeColumns()
{
    const bool wide = width() >= WIDE, high = height() >= HIGH, low = height() < LOW;

    m_grid->setColumnMinimumWidth(0, wide ? 500 : 420);
    layout()->itemAt(1)->widget()->setFixedWidth(wide ? 500 : 420);
    for (int i = 0; i < 3; i++) {
        m_axes[i]->setFixedHeight(high ? 78 : low ? 54 : 64);
        m_zero[i]->setFixedHeight(low ? 46 : 52);
        mark(m_work[i], "small", !wide || !high);
    }
    foreach (QPushButton *button, QList<QPushButton*>() << m_zeroXY << m_goXY) button->setFixedHeight(low ? 44 : 48);
    for (QSpacerItem *gap : m_gaps) gap->changeSize(0, low ? 8 : 12, QSizePolicy::Minimum, QSizePolicy::Fixed);
    m_setup->layout()->invalidate();

    foreach (QPushButton *button, QList<QPushButton*>() << m_open << m_main << m_unlock << m_raiseZ << m_stop)
        button->setFixedHeight(low ? 58 : 66);
    m_footer->setContentsMargins(20, low ? 10 : 16, 20, low ? 10 : 16);
    m_footer->setSpacing(low ? 8 : 12);
}

// The panel is above the 3D view, and the console below the panel: that shows what the
// controller answered, and the panel what can be done
int ShopView::panelHeight() const
{
    return m_panel->isHidden() ? 0 : m_panel->height();
}

void ShopView::placeOverView()
{
    QRect place = m_viewFrame->geometry();
    if (!m_panel->isHidden()) {
        QRect panel = place;
        panel.setHeight(m_panel->heightForWidth(place.width()));
        m_panel->setGeometry(panel);
        place.setTop(panel.bottom() + 1 + GAP);
    }
    place.setLeft(qMax(place.left(), place.right() - CONSOLEWIDTH + 1));

    // Its last line stays in sight when it gets smaller
    QPlainTextEdit *console = m_consoleFrame->findChild<QPlainTextEdit*>();
    QScrollBar *bar = console ? console->verticalScrollBar() : nullptr;
    const bool atEnd = bar && bar->value() == bar->maximum();
    m_consoleFrame->setGeometry(place);
    if (atEnd) QTimer::singleShot(0, bar, [=] { bar->setValue(bar->maximum()); });

    emit panelPlaced();
}

void ShopView::paintEvent(QPaintEvent *event)
{
    QPainter(this).fillRect(event->rect(), BACKGROUND);
}

void ShopView::resizeEvent(QResizeEvent *event)
{
    placeColumns();
    QWidget::resizeEvent(event);
}

void ShopView::showEvent(QShowEvent *event)
{
    // The last one installed comes first
    qApp->removeEventFilter(this);
    qApp->installEventFilter(this);
    QWidget::showEvent(event);
}

void ShopView::hideEvent(QHideEvent *event)
{
    if (!event->spontaneous() && isHidden()) qApp->removeEventFilter(this);
    QWidget::hideEvent(event);
}

bool ShopView::eventFilter(QObject *obj, QEvent *event)
{
    if (obj == m_viewFrame && event->type() == QEvent::Resize) placeOverView();
    if (isHidden()) return QWidget::eventFilter(obj, event);

    switch (event->type()) {
    case QEvent::Shortcut: {
        // The classic view's actions and menus are out of sight
        QWidget *widget = qobject_cast<QWidget*>(obj);
        if (widget ? widget->window() == window() && !isAncestorOf(widget)
                   : parentWidget()->actions().contains(qobject_cast<QAction*>(obj))) return true;
        break;
    }
    case QEvent::Resize:
        if (obj == parentWidget()) setGeometry(parentWidget()->rect());
        break;
    case QEvent::ShowToParent: {
        // It was just shown, or torn off
        QDockWidget *dock = qobject_cast<QDockWidget*>(obj);
        if (dock && dock->isFloating() && !dock->isHidden()) emit dockShown();
        break;
    }
    case QEvent::DragEnter:
    case QEvent::DragMove:
    case QEvent::Drop:
        // A dropped file is opened
        if (obj == parentWidget() && !m_state.mayOpen) {
            event->ignore();
            return true;
        }
        break;
    case QEvent::Close:
        // In the middle of loadFile(), or of a job. No question here: it would be in front of Stop
        if (obj == parentWidget() && m_controller && !m_controller->mayClose()) {
            event->ignore();
            return true;
        }
        break;
    default:
        break;
    }
    return QWidget::eventFilter(obj, event);
}

// Tab goes round in the view, and never to the classic controls below it
bool ShopView::focusNextPrevChild(bool next)
{
    QWidget *focused = qApp->focusWidget();
    QWidget *from = focused && isAncestorOf(focused) ? focused : this;

    for (QWidget *w = from;;) {
        w = next ? w->nextInFocusChain() : w->previousInFocusChain();
        if (w == from) break;
        if (isAncestorOf(w) && w->isVisible() && w->isEnabled() && !w->focusProxy()
                && (w->focusPolicy() & Qt::TabFocus)) {
            w->setFocus(next ? Qt::TabFocusReason : Qt::BacktabFocusReason);
            return true;
        }
    }
    if (from != this && !from->isEnabled()) setFocus();
    return true;
}

// frmMain gives the focus to its own controls, at the start of a job for example
void ShopView::onFocusChanged(QWidget *old, QWidget *now)
{
    if (isHidden() || !now || now == this || now->window() != window() || isAncestorOf(now)) return;

    if (old && isAncestorOf(old) && old->isEnabled()) old->setFocus(); else setFocus();
}
