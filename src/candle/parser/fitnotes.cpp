// This file is a part of "Candle" application.

#include <QRegularExpression>
#include <cmath>
#include <cstring>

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

// Whether a line without comments holds only what words are made of, and begins with one.
// The parser passes over anything else
bool isPlain(const QString &line)
{
    bool first = true, number = false;
    for (const QChar c : line) {
        if (c.isSpace() || c == '/') continue;
        const char letter = c.toUpper().toLatin1();
        const bool isLetter = letter >= 'A' && letter <= 'Z', isDigit = letter >= '0' && letter <= '9';
        if (!isLetter && !isDigit && (letter == 0 || !strchr("+-.", letter))) return false;
        if (first && !(number && isDigit)) {
            if (!isLetter) return false;
            first = letter == 'N' && !number;
            number = true;
        }
    }
    return true;
}

// As the controllers read it: a comment ends at the first closing bracket
QString withoutComments(const QString &line)
{
    if (!line.contains('(')) return line.section(';', 0, 0);

    QString rest;
    bool comment = false;
    for (const QChar c : line) {
        if (comment) comment = c != ')';
        else if (c == '(') comment = true;
        else if (c == ';') break;
        else rest += c;
    }
    return rest;
}

// What a controller makes of a line without its comments
struct Reading
{
    // Nothing: no controller does anything in the line, and none goes on in another way.
    // Unsure: a system command, or a line that one refuses and another one runs
    enum Kind { Words, Nothing, Unsure } kind;
    QStringList words;
};

// They all read a line from its start, and refuse all of it at the first thing that is no
// word. But FluidNC drops a bracket that closes nothing, and grblHAL knows expressions. So
// a line is nothing only if it is no word that it begins with
Reading readingOf(const QString &rest)
{
    static const QRegularExpression ignored("[\\s/)]");
    static const QRegularExpression system("^(N\\d+)?[$\\[{#%]");
    static const QRegularExpression word("\\G([A-Z][-+]?(?:\\d+\\.?\\d*|\\.\\d+))");

    const QString line = QString(rest).remove(ignored).toUpper();
    if (line.contains(system)) return { Reading::Unsure, {} };

    QStringList words;
    int read = 0;
    QRegularExpressionMatchIterator matches = word.globalMatch(line);
    while (matches.hasNext()) {
        words << matches.next().captured(1);
        read += words.last().length();
    }
    const bool whole = read == line.length();
    if (whole && !rest.contains(')')) return { Reading::Words, words };

    // Whether these are run is up to the controller
    static const QRegularExpression harmless("^([FNST].*|M0*[345789])$");
    foreach (const QString &w, words) if (!w.contains(harmless)) return { Reading::Unsure, {} };
    if (!whole && line.mid(read).contains(QRegularExpression("^[A-Z]?[#\\[<]"))) return { Reading::Unsure, {} };
    return { Reading::Nothing, {} };
}

// Those by which the parser would move, or go on in another way
QStringList placing(const QStringList &words)
{
    QStringList list;
    foreach (const QString &word, words) {
        const char letter = word.isEmpty() ? 0 : word.at(0).toUpper().toLatin1();
        if (letter && strchr("GXYZIJKR", letter)) list << letter + QString::number(word.mid(1).toDouble());
    }
    return list;
}

}

void FitNotes::setUnclear(const QString &word)
{
    if (!m_unclear.isEmpty()) return;
    m_unclear = word;
    m_unclearLine = m_line;
}

void FitNotes::startLine(const QString &line, const QStringList &words)
{
    m_line++;
    m_refused = false;
    m_words.clear();
    const QString rest = withoutComments(line);
    if (!line.contains('(') && isPlain(rest)) return;       // then both read the same

    const Reading reading = readingOf(rest);
    const QStringList seen = placing(words);
    if (reading.kind == Reading::Unsure) {
        const QString text = rest.simplified().remove(' ');
        const bool system = !text.isEmpty() && QString("$[{#%").contains(text[0]);
        setUnclear(!system && (line.contains('(') || line.contains(')')) ? "(" : text);
    } else if (reading.kind == Reading::Words) {
        // If the parser places it the same, the others are only parts of a comment
        if (placing(reading.words) != seen) setUnclear("(");
        m_words = reading.words;
        return;
    }

    m_refused = true;
    foreach (const QString &word, seen) {
        if (axisOf(word.at(0).toLatin1())) m_unknown |= axisOf(word.at(0).toLatin1());
        // The parser would go on with that. Which straight line it is does not matter
        else if (word.startsWith('G') && ((word != "G0" && word != "G1") || m_motion >= 20)) setUnclear("(");
    }
}

void FitNotes::addLine(const QStringList &args, const QVector3D &place, int command)
{
    m_marks = NoMove;
    if (m_refused) return;
    const QStringList words = m_words.isEmpty() ? args : m_words;

    int given = 0;                          // axes
    double values[3] = { 0, 0, 0 };
    bool moved = false, machine = false, reference = false;
    int centre = 0;                         // axes for which it is given
    double centres[3] = { 0, 0, 0 };
    bool dwell = false;
    int motion = m_motion;
    QString firstAxis, radius, unused, machineWord, toolChange;

    foreach (const QString &word, words) {
        const char letter = word.isEmpty() ? 0 : word.at(0).toUpper().toLatin1();
        bool ok;
        const double value = word.mid(1).toDouble(&ok);
        // Not a line of G-code: a setting, a variable, a jog
        if (letter < 'A' || letter > 'Z' || !ok) {
            setUnclear(word);
            return;
        }

        if (const int axis = axisOf(letter)) {
            if (given & axis) setUnclear(word);
            given |= axis;
            values[letter - 'X'] = value;
            if (firstAxis.isEmpty()) firstAxis = word;
        }
        if (letter == 'I' || letter == 'J' || letter == 'K') {
            centre |= 1 << (letter - 'I');
            centres[letter - 'I'] = value;
        }
        if (letter == 'R') radius = word;
        if (letter == 'P' || letter == 'L') unused = word;

        if (letter == 'M') {
            const int code = qRound(value);
            if (code == 6) {
                m_changesTool = true;
                toolChange = word;
            } else if (code == 2 || code == 30) {
                m_ended = true;
            } else if (code == 98 || code == 99) {
                setUnclear(word);
            }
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
            m_plane = code;
            break;
        case 200: case 210:
            // The parser keeps the numbers: what was 10 mm is 10 inches then
            if (m_metric != (code == 210)) m_unknown = AllAxes;
            m_metric = code == 210;
            m_unitsTold = true;
            break;
        case 280: case 300: case 530:
            if (machine) setUnclear(word);
            machine = true;
            reference = code != 530;
            machineWord = word;
            break;
        case 281: case 301:
            if (given) setUnclear(word);
            break;
        case 490:
            if (!m_toolOffsetLine) m_toolOffsetLine = m_line;
            break;
        case 540: case 550: case 560: case 570: case 580: case 590: {
            int &line = m_systemLines[(code - 540) / 10];
            if (!line) line = m_line;
            break;
        }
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

    const bool arc = !machine && motion >= 20 && (given || centre || !radius.isEmpty());
    if (given || arc) {
        if (dwell) setUnclear(firstAxis.isEmpty() ? "G4" : firstAxis);
        if (m_ended) setUnclear("M30");
        if (!toolChange.isEmpty()) setUnclear(toolChange);
    }

    if (machine) {
        if (given && !reference && motion >= 20) setUnclear(machineWord);
        for (int axis = 0; axis < 3; axis++) {
            if (!(given & 1 << axis)) continue;
            double value = values[axis];
            // G53 is always absolute. The others go to the place that is named, and from
            // there to one that is stored in the controller and not known here
            if (reference && !m_distanceTold) m_assumptions |= Absolute;
            if (reference && !m_absolute) {
                if (value == 0) continue;       // on the way from where it is
                if (m_unknown & 1 << axis) setUnclear("G91");
                value += place[axis];
            }
            if (value != 0 && !m_unitsTold) m_assumptions |= Metric;
            m_targets.append({ axis, float(m_metric ? value : value * 25.4), !reference, command });
        }
        m_unknown |= given || !reference ? given : int(AllAxes);
    } else if (given || arc) {
        // The parser moves only after a G0 to G3, the controller goes on with the last
        if (motion < 0) setUnclear(firstAxis);

        if (given && !m_unitsTold) m_assumptions |= Metric;
        if (given && !m_distanceTold) m_assumptions |= Absolute;

        if (arc) {
            if (!m_planeTold) m_assumptions |= PlaneXY;
            const int plane = m_plane == 170 ? X | Y : m_plane == 180 ? X | Z : Y | Z;
            const QString word = QString("G%1").arg(motion / 10);
            // Where an arc goes depends on where it starts
            if (m_unknown & plane) setUnclear(word);

            // Where the controller refuses an arc, the next lines start from another place.
            // A full circle that names no axis of the plane it refuses, too: that matters
            // only if the next lines are relative
            if (!m_absolute && given && !(given & plane)) setUnclear(word);
            const double unit = m_metric ? 1 : 25.4;
            double way[3] = { 0, 0, 0 };
            for (int axis = 0; axis < 3; axis++)
                if (given & plane & 1 << axis) way[axis] = (values[axis] - (m_absolute ? place[axis] : 0)) * unit;
            if (!radius.isEmpty()) {
                const double chord = hypot(way[0], way[1]), diameter = 2 * radius.mid(1).toDouble() * unit;
                // Whether a half circle is a little too long is up to the controller. It
                // refuses one that is clearly so, and one that goes nowhere
                if (centre || m_plane != 170 || diameter <= 0 || chord == 0 || chord > diameter + 0.01)
                    setUnclear(radius);
            } else {
                if (!centre || centre & ~plane) setUnclear(word);
                double before = 0, after = 0;
                for (int axis = 0; axis < 3; axis++) {
                    before = hypot(before, centres[axis] * unit);
                    after = hypot(after, way[axis] - centres[axis] * unit);
                }
                // The limits are Grbl's
                const double error = qAbs(after - before);
                if (error > 0.005 && (error > 0.5 || error > 0.001 * before)) setUnclear(word);
            }
        } else if (centre || !radius.isEmpty()) {
            setUnclear(firstAxis);
        }
        if (!unused.isEmpty()) setUnclear(unused);
        if (!m_absolute && given & m_unknown) setUnclear("G91");
        m_marks = FromUnknown * m_unknown | (arc && !radius.isEmpty() ? ByRadius : 0);
        if (m_absolute) m_unknown &= ~given;
        m_moves++;
    }

    if (!toolChange.isEmpty()) m_unknown = AllAxes;
}

void FitNotes::withoutPoint(int command)
{
    for (int i = m_targets.count() - 1; i >= 0 && m_targets[i].command == command; i--) m_targets[i].command = -1;
}

bool FitNotes::isHarmless(const QString &line, const QString &system)
{
    static const QRegularExpression harmless("^([MSFTNP]\\d+(\\.\\d*)?|G0*(4|17|21|40|80|90|94))$");

    // Something for the controller itself, or for a script
    if (line.contains(QRegularExpression("[$\\[{#%]"))) return false;

    const QString rest = withoutComments(line);
    const Reading reading = readingOf(rest);
    if (reading.kind != Reading::Words) return reading.kind == Reading::Nothing;

    foreach (const QByteArray &arg, GcodePreprocessorUtils::splitCommand(rest)) {
        const QString word = QString(arg).toUpper();
        if (word == system || word == "") continue;
        if (!word.contains(harmless)) return false;
        const int code = word.mid(1).toInt();
        if (word.startsWith('M') && (code == 2 || code == 30 || code == 98 || code == 99)) return false;
    }
    return true;
}
