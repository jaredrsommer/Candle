// The buttons of the shop view: only a push of the mouse works the machine, and every
// push has an end.

#include <QSignalSpy>
#include <QtTest>

#include "shopview/shopbuttons.h"

class TestShopButtons : public QObject
{
    Q_OBJECT

private slots:
    void init()
    {
        m_window.reset(new QWidget);
        m_window->resize(300, 100);
        m_button = new JogButton("X+", m_window.data());
        m_button->setGeometry(0, 0, 100, 50);
        m_window->show();
        QVERIFY(QTest::qWaitForWindowExposed(m_window.data()));
        m_pressed.reset(new QSignalSpy(m_button, &QAbstractButton::pressed));
        m_ended.reset(new QSignalSpy(m_button, &JogButton::ended));
    }

    void releaseEndsIt()
    {
        QTest::mousePress(m_button, Qt::LeftButton);
        QCOMPARE(m_pressed->count(), 1);
        QCOMPARE(m_ended->count(), 0);
        QTest::mouseRelease(m_button, Qt::LeftButton);
        QCOMPARE(m_ended->count(), 1);
    }

    // Passes without the button's own EnabledChange code, too: Qt itself lets go of a button
    // that is disabled while it is pressed. This checks what the view relies on, not that code
    void disablingEndsIt()
    {
        QTest::mousePress(m_button, Qt::LeftButton);
        m_button->setEnabled(false);
        QVERIFY(m_ended->count() > 0);
        m_ended->clear();
        m_button->setEnabled(true);
        QCOMPARE(m_ended->count(), 0);
        QCOMPARE(m_pressed->count(), 1);
    }

    void hidingEndsIt_data()
    {
        QTest::addColumn<bool>("parent");
        QTest::newRow("itself") << false;
        QTest::newRow("with its parent") << true;
    }

    void hidingEndsIt()
    {
        QFETCH(bool, parent);
        QTest::mousePress(m_button, Qt::LeftButton);
        if (parent) m_window->hide(); else m_button->hide();
        QVERIFY(m_ended->count() > 0);
    }

    void theMouseComingBackDoesNotStartIt()
    {
        QTest::mousePress(m_button, Qt::LeftButton);
        move(QPoint(200, 80));
        QCOMPARE(m_ended->count(), 1);
        move(QPoint(20, 20));
        QCOMPARE(m_pressed->count(), 1);
        QVERIFY(!m_button->isDown());
    }

    void keysDoNothing_data()
    {
        QTest::addColumn<int>("key");
        QTest::newRow("Space") << int(Qt::Key_Space);
        QTest::newRow("Return") << int(Qt::Key_Return);
        QTest::newRow("Enter") << int(Qt::Key_Enter);
    }

    void keysDoNothing()
    {
        QFETCH(int, key);
        QSignalSpy clicked(m_button, &QAbstractButton::clicked);
        QTest::keyClick(m_button, Qt::Key(key));
        QCOMPARE(m_pressed->count(), 0);
        QCOMPARE(clicked.count(), 0);
    }

private:
    void move(QPoint to)
    {
        QMouseEvent event(QEvent::MouseMove, to, m_button->mapToGlobal(to), Qt::NoButton,
            Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(m_button, &event);
    }

    QScopedPointer<QWidget> m_window;
    JogButton *m_button = nullptr;
    QScopedPointer<QSignalSpy> m_pressed, m_ended;
};

QTEST_MAIN(TestShopButtons)
#include "tst_shopbuttons.moc"
