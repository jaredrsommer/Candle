// This file is a part of "Candle" application.

#include <QtTest>
#include <QCoreApplication>
#include <QSettings>
#include <QTemporaryDir>

#include "utils/portable.h"

// QSettings defaults are process-wide, so the order of these slots matters
class TestPortable : public QObject
{
    Q_OBJECT

private slots:
    void withoutMarkerNothingChanges()
    {
        QTemporaryDir d;
        QVERIFY(!Portable::apply(d.path()));
        QVERIFY(!Portable::active());
        QCOMPARE(Portable::settingsDir(), QString());
        QCOMPARE(QSettings::defaultFormat(), QSettings::NativeFormat);
    }

    void markerKeepsSettingsInFolder()
    {
        QTemporaryDir d(QDir::tempPath() + "/candle shop XXXXXX");
        QFile f(d.path() + "/portable.ini");
        QVERIFY(f.open(QIODevice::WriteOnly));
        f.close();

        QVERIFY(Portable::apply(d.path()));
        QVERIFY(Portable::active());
        QCOMPARE(Portable::settingsDir(), d.path() + "/settings");

        QCoreApplication::setOrganizationName("Candle");
        QCoreApplication::setApplicationName("Candle");
        QSettings s;
        s.setValue("a", 1);
        s.sync();
        QVERIFY(s.fileName().startsWith(d.path() + "/settings/"));
        QVERIFY(QFile::exists(s.fileName()));
    }

    // Other users of the PC can write the system-wide files, so nothing from
    // outside the folder may show up in a portable copy
    void portableCopyReadsNothingFromOutsideItsFolder()
    {
        QTemporaryDir outside;
        QTemporaryDir plain;
        QTemporaryDir portable;
        QFile f(portable.path() + "/portable.ini");
        QVERIFY(f.open(QIODevice::WriteOnly));
        f.close();

        // Stand-ins for the places this PC's other programs and users write to
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, outside.path() + "/user");
        QSettings::setPath(QSettings::IniFormat, QSettings::SystemScope, outside.path() + "/system");
        const QStringList planted = { "user/Candle/Candle.ini", "user/Candle.ini",
                                      "system/Candle/Candle.ini", "system/Candle.ini" };
        for (const QString &file : planted) {
            QSettings s(outside.path() + "/" + file, QSettings::IniFormat);
            s.setValue("planted/" + QString(file).replace('/', '_'), 1);
            s.sync();
            QCOMPARE(s.status(), QSettings::NoError);
        }

        QCoreApplication::setOrganizationName("Candle");
        QCoreApplication::setApplicationName("Candle");

        QVERIFY(!Portable::apply(plain.path()));
        {
            QSettings s(QSettings::IniFormat, QSettings::UserScope, "Candle", "Candle");
            QCOMPARE(s.allKeys().size(), planted.size());
        }

        QVERIFY(Portable::apply(portable.path()));
        QSettings s;
        QCOMPARE(s.allKeys(), QStringList());

        // settingsDir() follows the last apply()
        QVERIFY(!Portable::apply(plain.path()));
        QCOMPARE(Portable::settingsDir(), QString());
    }
};

QTEST_GUILESS_MAIN(TestPortable)

#include "tst_portable.moc"
