// This file is a part of "Candle" application.

#include <QRegularExpression>

#include "fitnotes.h"
#include "gcodepreprocessorutils.h"

namespace {

// G codes that GcodeParser follows, or that do not matter for where the program goes.
// In tenths: 382 is G38.2
bool isKnown(int code)
{
    switch (code) {
    case 0: case 10: case 20: case 30:              // moves
    case 40:                                        // dwell
    case 170: case 180: case 190:
    case 200: case 210:
    case 280: case 281: case 300: case 301:
    case 400: case 490: case 530: case 610: case 800:
    case 540: case 550: case 560: case 570: case 580: case 590:
    case 900: case 910: case 911: case 930: case 940:
        return true;
    default:
        return false;
    }
}

int axisOf(char letter)
{
    return letter == 'X' ? FitNotes::X : letter == 'Y' ? FitNotes::Y : letter == 'Z' ? FitNotes::Z : 0;
}

}

void FitNotes::addLine(const QStringList &words)
{
    int absolute = 0, relative = 0;         // axes given, by the mode of this line
    int given = 0;
    bool moved = false, machine = false, reference = false, toolChange = false;
    bool centre = false, dwell = false;
    int motion = m_motion;
    QString firstAxis, radius;

    foreach (const QString &word, words) {
        const char letter = word.isEmpty() ? 0 : word.at(0).toUpper().toLatin1();
        bool ok;
        const double value = word.mid(1).toDouble(&ok);
        // Not a line of G-code: a setting, a variable, a jog
        if (letter < 'A' || letter > 'Z' || !ok) {
            setUnclear(word);
            return;
        }

        if (axisOf(letter)) {
            given |= axisOf(letter);
            if (firstAxis.isEmpty()) firstAxis = word;
        }
        if (letter == 'I' || letter == 'J' || letter == 'K') centre = true;
        if (letter == 'R') radius = word;

        if (letter == 'M') {
            const int code = qRound(value);
            if (code == 6) toolChange = m_changesTool = true;
            else if (code == 2 || code == 30) m_ended = true;
            else if (code == 98 || code == 99) setUnclear(word);
        }
        if (letter != 'G') continue;

        const int code = qRound(value * 10);
        if (!isKnown(code)) setUnclear(word);
        // The parser goes by the order of the words, the controller does not
        const bool mode = (code >= 170 && code <= 210) || code == 900 || code == 910;
        if (moved && mode) setUnclear(word);

        switch (code) {
        case 0: case 10: case 20: case 30:
            if (moved) setUnclear(word);
            moved = true;
            motion = code;
            break;
        case 40:
            dwell = true;
            break;
        case 170: case 180: case 190:
            m_planeTold = true;
            m_planeXY = code == 170;
            break;
        case 200: case 210:
            // The parser keeps the numbers: what was 10 mm is 10 inches then
            if (m_metric != (code == 210)) m_unknown = AllAxes;
            m_metric = code == 210;
            m_unitsTold = true;
            break;
        case 280: case 300:
            machine = reference = true;
            break;
        case 281: case 301:
            if (given) setUnclear(word);
            break;
        case 490:
            m_cancelsToolOffset = true;
            break;
        case 530:
            machine = true;
            break;
        case 540: case 550: case 560: case 570: case 580: case 590:
            m_systems |= 1 << (code - 540) / 10;
            break;
        case 800:
            motion = -1;
            break;
        case 900: case 910:
            m_absolute = code == 900;
            m_distanceTold = true;
            break;
        }
    }
    m_motion = motion;

    if (machine) {
        m_unknown |= given || !reference ? given : int(AllAxes);
    } else if (given || (motion >= 20 && (centre || !radius.isEmpty()))) {
        if (dwell) setUnclear(firstAxis);
        if (m_ended) setUnclear("M30");
        // The parser moves only after a G0 to G3, the controller goes on with the last
        if (motion < 0) setUnclear(firstAxis.isEmpty() ? "I" : firstAxis);

        if (given && !m_unitsTold) m_assumptions |= Metric;
        if (given && !m_distanceTold) m_assumptions |= Absolute;
        (m_absolute ? absolute : relative) = given;

        if (motion >= 20) {
            if (!m_planeTold) m_assumptions |= PlaneXY;
            const QString arc = QString("G%1").arg(motion / 10);
            // Where an arc goes depends on where it starts
            if ((!centre && radius.isEmpty()) || m_unknown & (m_planeXY ? X | Y : int(AllAxes))) setUnclear(arc);
            if (!radius.isEmpty() && !centre && (!m_planeXY || radius.mid(1).toDouble() <= 0)) setUnclear(radius);
        }
        if (relative & m_unknown) setUnclear("G91");
        m_unknown &= ~absolute;
    }

    if (toolChange) m_unknown = AllAxes;
}

bool FitNotes::isHarmless(const QString &line, const QString &system)
{
    static const QRegularExpression harmless("^([MSFTNP]\\d+(\\.\\d*)?|G0*(4|17|21|40|80|90|94))$");

    // Something for the controller itself, or for a script
    if (line.contains(QRegularExpression("[$\\[{#%]"))) return false;

    foreach (const QByteArray &arg, GcodePreprocessorUtils::splitCommand(GcodePreprocessorUtils::removeComment(line))) {
        const QString word = QString(arg).toUpper();
        if (word == system || word == "") continue;
        if (!word.contains(harmless)) return false;
        const int code = word.mid(1).toInt();
        if (word.startsWith('M') && (code == 2 || code == 30 || code == 98 || code == 99)) return false;
    }
    return true;
}
