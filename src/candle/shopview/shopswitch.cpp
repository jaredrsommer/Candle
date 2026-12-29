// This file is a part of "Candle" application.

// The part of frmMain that opens and closes the shop view. It is here to keep
// frmmain.cpp close to upstream's.

#include <QDockWidget>
#include <QLayout>
#include <QMessageBox>
#include <QProgressDialog>
#include <QSettings>
#include <QThread>
#include <QTimer>

#include "../frmmain.h"
#include "../ui_frmmain.h"
#include "../utils/portable.h"
#include "../utils/util.h"
#include "shopcontroller.h"
#include "shopview.h"

namespace {

// What a screen of 768 lines leaves beside the title bar and the taskbar of Windows 10
const QSize SMALLEST(1024, 690);

// The mockup's colors for the 3D view
const char *const VIEWBACKGROUND = "#151a1e";
const char *const PATH = "#73828c";
const char *const DONE = "#f0b64a";
const char *const TOOL = "#e6ebee";
const char *const OUTLINE = "#9aa8b2";
const char *const GRID = "#2b343a";
const char *const AXISCOLORS[] = { "#ff8577", "#7fd48b", "#7db8ff" };

// The 3D view is drawn anew all the time, and with it the whole window
const int VIEWFPS = 25;

// And the thread that draws it also answers a click on Stop. Of a program with more lines, short
// ones are drawn as one. On two slow processors without a graphics card a frame takes 0.2 s then
const int VIEWLINES = 40000;

const int BUTTONSIZE = 44;
const int ICONSIZE = 28;

// Leaves a widget of the same size in its place, so that the docks do not move
void lend(QWidget *widget, QWidget *&placeholder)
{
    if (!placeholder) placeholder = new QWidget;
    placeholder->setMinimumSize(widget->minimumSizeHint().expandedTo(widget->minimumSize()));
    placeholder->setSizePolicy(widget->sizePolicy());
    delete widget->parentWidget()->layout()->replaceWidget(widget, placeholder);
    placeholder->show();
}

void takeBack(QWidget *widget, QWidget *placeholder)
{
    delete placeholder->parentWidget()->layout()->replaceWidget(placeholder, widget);
    placeholder->setParent(nullptr);
    widget->show();
}

}

bool frmMain::isShopViewOpen() const
{
    return m_shopView && !m_shopView->isHidden();
}

bool frmMain::visualizerVisible() const
{
    return isShopViewOpen() || ui->dockVisualizer->isVisible();
}

void frmMain::setShopView(bool on)
{
    // "Start" would probe the heightmap. And loadFile() is not done with the 3D view
    if (on == isShopViewOpen() || (on && m_heightMapMode) || m_programLoading) return;

    if (!m_shopView) {
        m_shopView = new ShopView(this);
        m_shopView->setController(m_shop);
        connect(m_shopView, &ShopView::classicClicked, this, [=] { setShopView(false); });
        connect(m_shopView, &ShopView::openClicked, this, [=] {
            if (m_shop->state().mayOpen) on_cmdFileOpen_clicked();
        });
        connect(m_shopView, &ShopView::dockShown, this, &frmMain::hideFloatingDocks);
        connect(m_shopView, &ShopView::panelPlaced, this, &frmMain::placeVisualizerButtons);
        connect(ui->glwVisualizer, &GLWidget::resized, this, [=] { fitShopPicture(); });
    }

    if (on) {
        m_classicMinimumSize = minimumSize();
        setMinimumSize(SMALLEST);

        // Before they leave: the main window's style gave them their sizes
        m_classicVisualizerStyle = ui->glwVisualizer->styleSheet();
        foreach (QAbstractButton *button, ui->glwVisualizer->findChildren<QAbstractButton*>()
                 << ui->cmdCommandSend << ui->cmdClearConsole)
            m_classicButtonSizes[button] = { button->size(), button->minimumSize(),
                button->maximumSize(), button->iconSize() };

        lend(ui->glwVisualizer, m_visualizerPlaceholder);
        lend(ui->fraConsole, m_consolePlaceholder);
        m_shopView->takeVisualizer(ui->glwVisualizer);
        m_shopView->takeConsole(ui->fraConsole);

        m_shop->setActive(true);
        // A tap on Alt would open the menus below the view
        ui->menuBar->setEnabled(false);
        m_shopView->setGeometry(rect());
        m_shopView->show();
        m_shopView->raise();
        m_shopView->setFocus();
        hideFloatingDocks();
        applyShopLook();
    } else {
        // Hidden first: that lets go of a jog button
        m_shopView->hide();
        m_shop->setActive(false);
        ui->menuBar->setEnabled(true);

        takeBack(ui->glwVisualizer, m_visualizerPlaceholder);
        takeBack(ui->fraConsole, m_consolePlaceholder);
        restoreClassicLook();
        setMinimumSize(m_classicMinimumSize);
        // As it was, unless the user has moved it
        if (m_shopFitted && !ui->glwVisualizer->isMoved()) ui->glwVisualizer->fitDrawable(m_currentDrawer);
        m_shopFitted = false;
        foreach (const QPointer<QDockWidget> &dock, m_hiddenDocks) if (dock) dock->show();
        m_hiddenDocks.clear();
    }

    ui->glwVisualizer->setUpdatesEnabled(!isMinimized() && visualizerVisible());
    placeVisualizerButtons();
}

// A floating dock is a window of its own, above this one: it would cover the view, Stop
// included, and its buttons would still work
void frmMain::hideFloatingDocks()
{
    foreach (QDockWidget *dock, findChildren<QDockWidget*>()) {
        if (!dock->isFloating() || dock->isHidden()) continue;
        dock->hide();
        if (!m_hiddenDocks.contains(dock)) m_hiddenDocks << dock;
    }
}

// The layout of the classic view, to be saved from either view
QByteArray frmMain::saveLayout()
{
    // saveState() writes down whether a dock is hidden, which it asks this attribute
    foreach (const QPointer<QDockWidget> &dock, m_hiddenDocks)
        if (dock) dock->setAttribute(Qt::WA_WState_Hidden, false);
    const QByteArray state = saveState();
    foreach (const QPointer<QDockWidget> &dock, m_hiddenDocks)
        if (dock) dock->setAttribute(Qt::WA_WState_Hidden);
    return state;
}

// Called at the end of the constructor
void frmMain::loadShopView()
{
    if (!QSettings().value("General/shopView", Portable::active()).toBool()) return;

    // The view borrows widgets of the classic one. Those get their sizes from the style
    // sheet and the layout only when the window is shown, and that comes later. Nothing
    // is painted until then
    setUpdatesEnabled(false);
    QTimer::singleShot(0, this, [=] {
        setShopView(true);
        setUpdatesEnabled(true);
    });
}

void frmMain::saveShopView()
{
    QSettings().setValue("General/shopView", isShopViewOpen());
}

// A thread writes the toolpath into m_viewParser meanwhile, and nothing may read it: not
// the buttons and the painting of the 3D view, nor a status report. And the console is
// closed, as nothing may move
void frmMain::beginShopLoad(QProgressDialog &progress)
{
    if (isShopViewOpen()) {
        m_codeDrawer->setViewParser(&m_noParser);
        ui->glwVisualizer->setEnabled(false);
        ui->fraConsole->setEnabled(false);
        // It would close when the last line was read, and arcs take much longer after that
        progress.setAutoReset(false);
    }
    m_shop->programLoading();
}

// Stop has to work all the time, whether or not there is a progress window
void frmMain::waitForShopLoad(QProgressDialog &progress, const std::shared_ptr<std::atomic<bool>> &cancel,
    const std::atomic_int &rowsLoaded)
{
    if (!isShopViewOpen()) return;

    while (m_updateParserFuture.isRunning()) {
        if (progress.isVisible()) progress.setValue(qMin(int(rowsLoaded), progress.maximum()));
        qApp->processEvents();
        if (progress.wasCanceled()) *cancel = true;
        QThread::msleep(20);
    }
}

// Aborted. Part of a program must not be started
void frmMain::dropShopLoad()
{
    if (!isShopViewOpen()) return;

    m_viewParser.reset();
    m_programModel.data().clear();
    m_programModel.setSource(QSharedPointer<ProgramSource>());
    m_programFileName.clear();
    m_fileChanged = false;
    m_shop->programDropped();
}

void frmMain::endShopLoad()
{
    if (!isShopViewOpen()) return;

    m_codeDrawer->setViewParser(&m_viewParser);
    ui->glwVisualizer->setEnabled(true);
    ui->fraConsole->setEnabled(true);
}

void frmMain::finishShopLoad()
{
    // Unless nothing is left of it
    if (isShopViewOpen() && m_viewParser.getLineSegments()->count()) m_codeDrawer->usePrepared();
    m_shop->programLoaded();
    fitShopPicture(true);
}

// A box that is asked for anew all the time, but the picture is moved only when it has to be:
// not in a job, nor when the user has moved it
void frmMain::fitShopPicture(bool anyway)
{
    if (!isShopViewOpen() || m_programLoading || m_updateParserFuture.isRunning()
            || m_currentDrawer != m_codeDrawer) return;
    if (!anyway && (m_senderState != SenderStopped || ui->glwVisualizer->isMoved())) return;

    const QList<QVector3D> corners = shopPicture();
    if (corners.isEmpty()) return;

    QVector3D low = corners.first(), high = low;
    foreach (const QVector3D &corner, corners) {
        for (int i = 0; i < 3; i++) {
            low[i] = qMin(low[i], corner[i]);
            high[i] = qMax(high[i], corner[i]);
        }
    }
    const QSize size = ui->glwVisualizer->size();
    if (!anyway && m_shopFitted && low == m_fittedLow && high == m_fittedHigh && size == m_fittedSize) return;

    m_shopFitted = true;
    m_fittedLow = low;
    m_fittedHigh = high;
    m_fittedSize = size;
    ui->glwVisualizer->fitBox(low, high);
}

// Two opposite corners of the job, and then of the machine's outline
QList<QVector3D> frmMain::shopPicture()
{
    QList<QVector3D> corners;
    if (m_viewParser.getLineSegments()->count()) {
        corners << Util::nAssign(m_codeDrawer->getViewLowerBounds()) << Util::nAssign(m_codeDrawer->getViewUpperBounds());
    }
    if (m_machineBoundsDrawer->visible()) {
        const QRectF border = m_machineBoundsDrawer->borderRect();
        const QVector3D shift = m_machineBoundsDrawer->translation().column(3).toVector3D();
        corners << QVector3D(border.topLeft()) + shift << QVector3D(border.bottomRight()) + shift;
    }
    return corners;
}

// In the view that is open. If that is closed meanwhile, the other one asks.
// Ignore: send "~". Ok: go on without that. Abort: reset
int frmMain::askAboutError(const QString &errors)
{
    while (m_shop->isActive()) {
        const ShopController::ErrorChoice choice = m_shop->askError(errors);
        if (choice == ShopController::SkipOnly) return QMessageBox::Ok;
        if (choice != ShopController::ViewSwitched)
            return choice == ShopController::SkipAndResume ? QMessageBox::Ignore : QMessageBox::Abort;
    }
    return m_senderErrorBox->exec();
}

// Of the 3D view and the console. The settings keep the colors of the classic view: they
// can be changed only there
void frmMain::applyShopLook()
{
    m_codeDrawer->setColorNormal(PATH);
    m_codeDrawer->setColorDrawn(DONE);
    m_codeDrawer->setColorHighlight(TOOL);
    // Red is for faults only
    m_codeDrawer->setColorZMovement(PATH);
    m_codeDrawer->setColorStart(OUTLINE);
    m_codeDrawer->setColorEnd(OUTLINE);
    m_codeDrawer->setLineLimit(VIEWLINES);
    m_toolDrawer->setColor(QColor(TOOL));
    m_selectionDrawer->setColor(QColor(TOOL));
    m_machineBoundsDrawer->setPrimaryColor(QColor(GRID));
    m_machineBoundsDrawer->setSecondaryColor(QColor(OUTLINE));
    m_originDrawer->setColors(QColor(AXISCOLORS[0]), QColor(AXISCOLORS[1]), QColor(AXISCOLORS[2]));
    updateColors();

    ui->glwVisualizer->setFps(qMin(VIEWFPS, m_settings->fps()));
    ui->glwVisualizer->setPaced(true);
    ui->glwVisualizer->setColorBackground(QColor(VIEWBACKGROUND));
    ui->glwVisualizer->setInfoVisible(false);
    ui->glwVisualizer->setStyleSheet(QString());

    foreach (QAbstractButton *button, m_classicButtonSizes.keys()) {
        button->setFixedSize(BUTTONSIZE, BUTTONSIZE);
        button->setIconSize(QSize(ICONSIZE, ICONSIZE));
        Util::invertButtonIconColors(button);
    }
}

void frmMain::restoreClassicLook()
{
    m_codeDrawer->setColorNormal(m_settings->colors("ToolpathNormal"));
    m_codeDrawer->setColorDrawn(m_settings->colors("ToolpathDrawn"));
    m_codeDrawer->setColorHighlight(m_settings->colors("ToolpathHighlight"));
    m_codeDrawer->setColorZMovement(m_settings->colors("ToolpathZMovement"));
    m_codeDrawer->setColorStart(m_settings->colors("ToolpathStart"));
    m_codeDrawer->setColorEnd(m_settings->colors("ToolpathEnd"));
    m_codeDrawer->setLineLimit(0);
    m_toolDrawer->setColor(m_settings->colors("Tool"));
    m_selectionDrawer->setColor(m_settings->colors("ToolpathHighlight"));
    m_machineBoundsDrawer->setPrimaryColor(m_settings->colors("GridPrimary"));
    m_machineBoundsDrawer->setSecondaryColor(m_settings->colors("GridSecondary"));
    m_originDrawer->setColors(Qt::red, Qt::green, Qt::blue);
    updateColors();

    ui->glwVisualizer->setFps(m_settings->fps());
    ui->glwVisualizer->setPaced(false);
    ui->glwVisualizer->setHurried(false);
    ui->glwVisualizer->setColorBackground(m_settings->colors("VisualizerBackground"));
    ui->glwVisualizer->setInfoVisible(true);
    ui->glwVisualizer->setStyleSheet(m_classicVisualizerStyle);
    for (auto size = m_classicButtonSizes.constBegin(); size != m_classicButtonSizes.constEnd(); ++size) {
        size.key()->setMinimumSize(size->minimum);
        size.key()->setMaximumSize(size->maximum);
        size.key()->resize(size->size);
        size.key()->setIconSize(size->icon);
    }
    adjustButtonIconColors();
}

void frmMain::updateColors()
{
    // Not while a thread rebuilds the toolpath: it updates the drawer itself when done
    if (!m_updateParserFuture.isRunning()) m_codeDrawer->update();
    m_toolDrawer->update();
    m_selectionDrawer->update();
    m_machineBoundsDrawer->update();
}
