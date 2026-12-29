// This file is a part of "Candle" application.

#ifndef SHOPPANEL_H
#define SHOPPANEL_H

#include <QFrame>

#include "shopstate.h"

class QLabel;
class QPushButton;

// What the shop view says over the 3D view, in place of message boxes: an alarm, an error,
// a tool change, a program that waits, the end of a job. It blocks nothing.
//
// Its buttons that make the machine move take the mouse only, as those of the view.
class ShopPanel : public QFrame
{
    Q_OBJECT

public:
    explicit ShopPanel(QWidget *parent);

    // Returns whether its height may have changed
    bool setState(const ShopState &state);

signals:
    void consoleClicked();
    void skipClicked();
    void stopClicked();
    void homeClicked();
    void unlockClicked();
    void toolCommandsAnswered(bool send);
    void messageClosed();

private:
    void showErrors(const ShopState &state, QString &title, QString &text);

    ShopState::Panel m_panel = ShopState::NoPanel;
    QLabel *m_title, *m_spindle, *m_text;
    QPushButton *m_console, *m_skip, *m_stop, *m_home, *m_unlock, *m_send, *m_dontSend, *m_close;
};

#endif // SHOPPANEL_H
