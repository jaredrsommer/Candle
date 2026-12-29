// The lines of a G-code file as Candle sends them, whatever becomes of the file

#include <QTemporaryDir>
#include <QTextStream>
#include <QtTest>

#include "tables/programsource.h"

class TestProgramSource : public QObject
{
    Q_OBJECT

private slots:
    void lines_data()
    {
        QTest::addColumn<QByteArray>("text");
        QTest::addColumn<int>("count");

        QTest::newRow("LF") << QByteArray("G21\nG0 X1\n") << 2;
        QTest::newRow("CRLF") << QByteArray("G21\r\nG0 X1\r\n") << 2;
        QTest::newRow("no last newline") << QByteArray("G21\nG0 X1") << 2;
        QTest::newRow("empty lines") << QByteArray("\n\nG21\n\n") << 4;
        QTest::newRow("BOM") << QByteArray("\xEF\xBB\xBFG21\nG0 X1\n") << 2;
        QTest::newRow("UTF-8") << QByteArray("\xEF\xBB\xBF(Fr\xC3\xA4ser \xE2\x8C\x80 6)\r\nG21 (\xC3\xBC)") << 2;
        QTest::newRow("one byte") << QByteArray("M") << 1;

        QByteArray big;
        for (int i = 0; i < 200000; i++) big += "G1 X" + QByteArray::number(i) + ".125 Y-3\r\n";
        QTest::newRow("large") << big << 200000;
    }

    void lines()
    {
        QFETCH(QByteArray, text);
        QFETCH(int, count);

        const QString path = write(text);
        QStringList wanted;
        {
            QFile file(path);
            QVERIFY(file.open(QFile::ReadOnly));
            QTextStream stream(&file);
            while (!stream.atEnd()) wanted << stream.readLine();
        }

        ProgramSource source;
        QVERIFY(source.open(path));
        QVector<int> offsets, lengths;
        source.scanLines(offsets, lengths);
        QCOMPARE(offsets.count(), count);
        QCOMPARE(lengths.count(), count);

        // Now the USB stick is pulled
        QVERIFY(QFile::resize(path, 0));
        QCOMPARE(texts(source, offsets, lengths), wanted);
        QVERIFY(QFile::remove(path));
        QCOMPARE(texts(source, offsets, lengths), wanted);
    }

    void refused()
    {
        ProgramSource source;
        bool unreadable = true;

        // Something else may load these
        foreach (const QByteArray &text, QList<QByteArray>() << QByteArray() << QByteArray("\xFF\xFEG\0", 4)
                 << QByteArray("\xFE\xFF\0G", 4)) {
            QVERIFY(!source.open(write(text), nullptr, &unreadable));
            QVERIFY(!unreadable);
            QVERIFY(!source.isOpen());
        }

        QString error;
        QVERIFY(!source.open(m_folder.filePath("none.nc"), &error, &unreadable));
        QVERIFY(unreadable);
        QVERIFY(!error.isEmpty());
    }

private:
    QTemporaryDir m_folder;

    QString write(const QByteArray &text)
    {
        QFile file(m_folder.filePath("job.nc"));
        if (!file.open(QFile::WriteOnly) || file.write(text) != text.size()) qFatal("cannot write");
        return file.fileName();
    }

    QStringList texts(const ProgramSource &source, const QVector<int> &offsets, const QVector<int> &lengths)
    {
        QStringList texts;
        for (int i = 0; i < offsets.count(); i++) texts << source.lineText(offsets.at(i), lengths.at(i));
        return texts;
    }
};

QTEST_GUILESS_MAIN(TestProgramSource)
#include "tst_programsource.moc"
