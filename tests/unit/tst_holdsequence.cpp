// This file is a part of "Candle" application.

#include <QtTest>

#include "shopview/alarmtext.h"
#include "shopview/holdsequence.h"

// Times are passed in, so nothing here waits
class TestHoldSequence : public QObject
{
    Q_OBJECT

    typedef HoldSequence H;

private slots:
    void stopWaitsForTheHoldToComplete()
    {
        H h;
        QCOMPARE(h.stop(H::Running, 0), H::SendHold);
        QCOMPARE(h.phase(), H::Stopping);
        QVERIFY(h.holdsSending());
        QCOMPARE(h.status(H::HoldMoving, 1500), H::Nothing);
        QCOMPARE(h.status(H::HoldDone, 3000), H::ResetHeld);
        QCOMPARE(h.phase(), H::None);
        QVERIFY(!h.holdsSending());
    }

    void stopGivesUpWhenNoHoldIsReported()
    {
        H h;
        QCOMPARE(h.stop(H::Running, 0), H::SendHold);
        QCOMPARE(h.status(H::Running, 1999), H::Nothing);
        QCOMPARE(h.tick(1999), H::Nothing);
        QCOMPARE(h.tick(2000), H::ResetLost);
        QCOMPARE(h.phase(), H::None);
        QCOMPARE(h.tick(2100), H::Nothing);

        // the same, noticed by a status report
        QCOMPARE(h.stop(H::Running, 5000), H::SendHold);
        QCOMPARE(h.status(H::Running, 7000), H::ResetLost);
    }

    void stopGivesUpWhenTheHoldDoesNotComplete()
    {
        H h;
        QCOMPARE(h.stop(H::Running, 0), H::SendHold);
        QCOMPARE(h.status(H::HoldMoving, 100), H::Nothing);
        QCOMPARE(h.tick(9999), H::Nothing);
        QCOMPARE(h.tick(10000), H::ResetLost);
        QCOMPARE(h.phase(), H::None);
    }

    void stopResetsAtOnceWhereAHoldDoesNotWork()
    {
        const QVector<H::Motion> motions { H::Homing, H::Alarmed, H::Other };
        for (H::Motion m : motions) {
            H h;
            QCOMPARE(h.stop(m, 0), H::ResetLost);
            QCOMPARE(h.phase(), H::None);
        }
    }

    void stopResetsAtOnceWhenNothingMoves()
    {
        H h;
        QCOMPARE(h.stop(H::HoldDone, 0), H::ResetHeld);
        QCOMPARE(h.phase(), H::None);
        QCOMPARE(h.stop(H::Idle, 0), H::ResetHeld);
        QCOMPARE(h.phase(), H::None);
    }

    void stopTwiceIsOneStop()
    {
        H h;
        QCOMPARE(h.stop(H::Running, 0), H::SendHold);
        QCOMPARE(h.stop(H::Running, 1000), H::Nothing);
        QCOMPARE(h.stop(H::HoldMoving, 1500), H::Nothing);
        QCOMPARE(h.phase(), H::Stopping);
        QCOMPARE(h.tick(2000), H::ResetLost);   // the first press counts
    }

    void aHoldReleasedDuringAStopIsAskedForAgain()
    {
        H h;
        h.stop(H::Running, 0);
        h.status(H::HoldMoving, 100);
        QCOMPARE(h.status(H::Running, 200), H::SendHold);
        QCOMPARE(h.phase(), H::Stopping);
        QCOMPARE(h.tick(10000), H::ResetLost);
    }

    void anAlarmDuringAStopResets()
    {
        H h;
        h.stop(H::Running, 0);
        QCOMPARE(h.status(H::Alarmed, 100), H::ResetLost);
        QCOMPARE(h.phase(), H::None);
    }

    void stoppingAJogRepeatsTheCancel()
    {
        H h;
        QCOMPARE(h.stop(H::Jogging, 0), H::SendJogCancel);
        QCOMPARE(h.phase(), H::Stopping);
        // a jog line that waited for room starts after the first cancel
        QCOMPARE(h.status(H::Jogging, 200), H::SendJogCancel);
        QCOMPARE(h.status(H::Jogging, 400), H::SendJogCancel);
        QCOMPARE(h.status(H::Idle, 600), H::Nothing);
        QCOMPARE(h.phase(), H::None);
    }

    void stoppingAJogGivesUpToo()
    {
        H h;
        h.stop(H::Jogging, 0);
        QCOMPARE(h.tick(1999), H::Nothing);
        QCOMPARE(h.tick(2000), H::ResetLost);   // silent

        h.stop(H::Jogging, 0);
        QCOMPARE(h.status(H::Jogging, 200), H::SendJogCancel);
        QCOMPARE(h.tick(9999), H::Nothing);
        QCOMPARE(h.status(H::Jogging, 10000), H::ResetLost);
        QCOMPARE(h.phase(), H::None);
    }

    void aJogSeenDuringAStopIsCancelled()
    {
        H h;
        QCOMPARE(h.stop(H::Running, 0), H::SendHold);
        QCOMPARE(h.status(H::Jogging, 200), H::SendJogCancel);
        QCOMPARE(h.status(H::Idle, 400), H::Nothing);
        QCOMPARE(h.phase(), H::None);
    }

    void aCutSeenDuringAJogStopIsHeld()
    {
        H h;
        QCOMPARE(h.stop(H::Jogging, 0), H::SendJogCancel);
        QCOMPARE(h.status(H::Running, 200), H::SendHold);
        QCOMPARE(h.status(H::HoldDone, 400), H::ResetHeld);
    }

    void pauseAndResume()
    {
        H h;
        QCOMPARE(h.pause(0), H::SendHold);
        QCOMPARE(h.phase(), H::Pausing);
        QVERIFY(h.holdsSending());
        QCOMPARE(h.pause(50), H::Nothing);
        QCOMPARE(h.resume(), H::Nothing);       // Grbl ignores ~ while braking
        QCOMPARE(h.phase(), H::Pausing);
        QCOMPARE(h.status(H::HoldMoving, 100), H::Nothing);
        QCOMPARE(h.phase(), H::Pausing);
        QCOMPARE(h.status(H::HoldDone, 300), H::Nothing);
        QCOMPARE(h.phase(), H::Paused);
        QVERIFY(h.holdsSending());
        QCOMPARE(h.tick(60000), H::Nothing);
        QCOMPARE(h.phase(), H::Paused);
        QCOMPARE(h.resume(), H::SendResume);
        QCOMPARE(h.phase(), H::None);
        QVERIFY(!h.holdsSending());
        QCOMPARE(h.resume(), H::Nothing);
    }

    void aPauseReleasedElsewhereEnds()
    {
        H h;
        h.pause(0);
        h.status(H::HoldDone, 100);
        QCOMPARE(h.status(H::Running, 200), H::Nothing);
        QCOMPARE(h.phase(), H::None);

        h.pause(1000);
        h.status(H::HoldMoving, 1100);
        QCOMPARE(h.status(H::Running, 1200), H::Nothing);
        QCOMPARE(h.phase(), H::None);

        h.pause(2000);
        h.status(H::HoldDone, 2100);
        QCOMPARE(h.status(H::Idle, 2200), H::Nothing);
        QCOMPARE(h.phase(), H::None);
    }

    void aReportFromBeforeThePauseDoesNotEndIt()
    {
        H h;
        h.pause(0);
        QCOMPARE(h.status(H::Running, 100), H::Nothing);
        QCOMPARE(h.status(H::Idle, 200), H::Nothing);
        QCOMPARE(h.phase(), H::Pausing);
    }

    void aPauseThatIsNotTakenIsAskedForAgain()
    {
        H h;
        h.pause(0);
        QCOMPARE(h.status(H::Running, 1999), H::Nothing);
        QCOMPARE(h.status(H::Running, 2000), H::SendHold);
        QCOMPARE(h.status(H::Running, 2100), H::Nothing);
        QCOMPARE(h.phase(), H::Pausing);
    }

    void anAlarmEndsAPause()
    {
        H h;
        h.pause(0);
        QCOMPARE(h.status(H::Alarmed, 100), H::Nothing);
        QCOMPARE(h.phase(), H::None);
    }

    void stopWhilePausing()
    {
        H h;
        h.pause(0);
        QCOMPARE(h.stop(H::Running, 100), H::Nothing);  // the hold is on its way
        QCOMPARE(h.phase(), H::Stopping);
        QCOMPARE(h.pause(150), H::Nothing);
        QCOMPARE(h.resume(), H::Nothing);
        QCOMPARE(h.phase(), H::Stopping);
        QCOMPARE(h.status(H::HoldMoving, 200), H::Nothing);
        QCOMPARE(h.status(H::HoldDone, 300), H::ResetHeld);
        QCOMPARE(h.phase(), H::None);

        h.pause(1000);
        h.status(H::HoldMoving, 1100);
        QCOMPARE(h.stop(H::HoldMoving, 5000), H::Nothing);
        QCOMPARE(h.tick(14999), H::Nothing);
        QCOMPARE(h.tick(15000), H::ResetLost);
    }

    void stopWhilePaused()
    {
        H h;
        h.pause(0);
        h.status(H::HoldDone, 100);
        QCOMPARE(h.stop(H::HoldDone, 5000), H::ResetHeld);
        QCOMPARE(h.phase(), H::None);

        // released elsewhere, and moving again
        h.pause(0);
        h.status(H::HoldDone, 100);
        QCOMPARE(h.stop(H::Running, 5000), H::SendHold);
        QCOMPARE(h.phase(), H::Stopping);
    }

    void clearForgetsEverything()
    {
        H h;
        h.stop(H::Running, 0);
        h.clear();
        QCOMPARE(h.phase(), H::None);
        QCOMPARE(h.tick(60000), H::Nothing);
        QCOMPARE(h.status(H::HoldDone, 60000), H::Nothing);
    }

    void alarmTexts()
    {
        QStringList texts;
        for (int code = 1; code <= 10; code++) {
            const QString text = alarmText(code);
            QVERIFY(!text.isEmpty());
            QVERIFY2(!text.startsWith("Alarm "), qPrintable(text));
            QVERIFY(!texts.contains(text));
            texts << text;
        }
        QCOMPARE(alarmText(0), QString("Alarm 0"));
        QCOMPARE(alarmText(11), QString("Alarm 11"));
    }
};

QTEST_APPLESS_MAIN(TestHoldSequence)
#include "tst_holdsequence.moc"
