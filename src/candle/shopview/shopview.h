// This file is a part of "Candle" application.

#ifndef SHOPVIEW_H
#define SHOPVIEW_H

#include <QWidget>

#include "shopstate.h"

class GLWidget;
class QButtonGroup;
class QGridLayout;
class QLabel;
class QProgressBar;
class QPushButton;
class QSpacerItem;
class QVBoxLayout;
class ShopController;
class ShopPanel;

// The dark screen for the machine. It covers the main window, whose own controls go on
// living below it, and shows a ShopState. It does nothing by itself: its buttons call the
// ShopController, and are enabled when that would do what they say.
//
// The 3D view and the console are the main window's, lent to it while it is open.
class ShopView : public QWidget
{
    Q_OBJECT

public:
    explicit ShopView(QWidget *parent);

    void setController(ShopController *controller);
    void setState(const ShopState &state);
    void takeVisualizer(GLWidget *visualizer);
    void takeConsole(QWidget *console);

    int panelHeight() const;    // of the 3D view, covered by the panel

signals:
    void openClicked();
    void classicClicked();
    void dockShown();           // a floating one, so it covers this
    void panelPlaced();

protected:
    bool eventFilter(QObject *obj, QEvent *event) override;
    bool focusNextPrevChild(bool next) override;
    void showEvent(QShowEvent *event) override;
    void hideEvent(QHideEvent *event) override;
    void resizeEvent(QResizeEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private slots:
    void onFocusChanged(QWidget *old, QWidget *now);
    void onMainClicked();

private:
    enum MainAction { NoAction, HomeAction, StartAction, StartAnywayAction, PauseAction, ResumeAction, GoOnAction,
        ReleaseAction };

    QWidget *createHeader();
    QWidget *createLeft();
    QWidget *createSetup();
    QWidget *createCutting();
    QWidget *createRight();
    QWidget *createFooter();
    QLayout *createAxis(int axis);
    QLayout *createJogPad();
    QLayout *createOverride(const QString &title, const QString &name, QLabel *&value,
        QPushButton *&minus, QPushButton *&plus);

    void showMain(const ShopState &state);
    void showNotice(const ShopState &state);
    void showProgress(const ShopState &state);
    void placeOverView();
    void placeColumns();

    ShopController *m_controller = nullptr;
    ShopState m_state;
    MainAction m_action = NoAction, m_pushedAction = NoAction;

    QGridLayout *m_grid;
    QLabel *m_stateText, *m_file, *m_system, *m_fit, *m_notice;
    QPushButton *m_consoleButton, *m_classic;

    QWidget *m_axes[3];
    QLabel *m_work[3];
    QWidget *m_setup, *m_cutting;       // one of them, below the axes
    QSpacerItem *m_gaps[3];             // in m_setup, around the buttons of the zero and the jog pad
    QLabel *m_bigPercent, *m_timeLeft, *m_line;
    QPushButton *m_zero[3], *m_zeroXY, *m_goXY;
    QList<QPushButton*> m_jog;
    QButtonGroup *m_steps, *m_speeds;

    GLWidget *m_visualizer = nullptr;
    QWidget *m_viewFrame, *m_consoleFrame;
    ShopPanel *m_panel;
    QLabel *m_feed, *m_spindle;
    QPushButton *m_feedMinus, *m_feedPlus, *m_spindleMinus, *m_spindlePlus;

    QVBoxLayout *m_footer;
    QLabel *m_percent, *m_time;
    QProgressBar *m_progress;
    QPushButton *m_open, *m_main, *m_unlock, *m_raiseZ, *m_stop;
};

#endif // SHOPVIEW_H
