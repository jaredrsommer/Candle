// This file is a part of "Candle" application.

#ifndef SHOPBUTTONS_H
#define SHOPBUTTONS_H

#include <QPushButton>

// A button that makes the machine do something. Only the mouse pushes it: a key that is
// held, or that something falls on, must not move the machine
class MachineButton : public QPushButton
{
    Q_OBJECT

public:
    explicit MachineButton(const QString &text, QWidget *parent = nullptr) : QPushButton(text, parent) {}

protected:
    void keyPressEvent(QKeyEvent *event) override;
    void keyReleaseEvent(QKeyEvent *event) override;
};

// Jogs as long as it is down. ended() comes when it is let go, and also when it is
// disabled or hidden, as there may be no release then. After that only a new push of
// the mouse starts again, and not the mouse coming back with its button still down
class JogButton : public MachineButton
{
    Q_OBJECT

public:
    explicit JogButton(const QString &text, QWidget *parent = nullptr);

signals:
    void ended();

protected:
    void changeEvent(QEvent *event) override;
    void hideEvent(QHideEvent *event) override;
    void mouseMoveEvent(QMouseEvent *event) override;
};

#endif // SHOPBUTTONS_H
