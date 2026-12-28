// This file is a part of "Candle" application.

#include "shopbuttons.h"

#include <QKeyEvent>
#include <QMouseEvent>

namespace {

bool pushes(const QKeyEvent *event)
{
    return event->key() == Qt::Key_Space || event->key() == Qt::Key_Select
        || event->key() == Qt::Key_Return || event->key() == Qt::Key_Enter;
}

}

void MachineButton::keyPressEvent(QKeyEvent *event)
{
    if (!pushes(event)) QPushButton::keyPressEvent(event);
}

void MachineButton::keyReleaseEvent(QKeyEvent *event)
{
    if (!pushes(event)) QPushButton::keyReleaseEvent(event);
}

JogButton::JogButton(const QString &text, QWidget *parent) : MachineButton(text, parent)
{
    connect(this, &QAbstractButton::released, this, &JogButton::ended);
}

void JogButton::changeEvent(QEvent *event)
{
    MachineButton::changeEvent(event);
    if (event->type() == QEvent::EnabledChange && !isEnabled()) emit ended();
}

void JogButton::hideEvent(QHideEvent *event)
{
    MachineButton::hideEvent(event);
    emit ended();
}

void JogButton::mouseMoveEvent(QMouseEvent *event)
{
    // Qt would push it again
    if (isDown()) MachineButton::mouseMoveEvent(event);
}
