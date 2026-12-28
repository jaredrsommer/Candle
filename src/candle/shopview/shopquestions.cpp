// This file is a part of "Candle" application.

#include "shopquestions.h"

int ShopQuestions::ask(Kind kind, const std::function<void()> &shown)
{
    Question question;
    question.kind = kind;
    m_questions.append(&question);
    shown();

    // It returns without an answer only when Candle quits
    if (!question.answer) question.loop.exec();
    m_questions.removeOne(&question);
    return question.answer ? question.answer : Stopped;
}

void ShopQuestions::answer(Kind kind, int answer)
{
    foreach (Question *question, m_questions) {
        if (question->kind != kind || question->answer) continue;
        question->answer = answer;
        question->loop.quit();
        return;
    }
}

void ShopQuestions::endAll(End end)
{
    foreach (Question *question, m_questions) {
        // An answer that could not return yet, below another question, does not outlive a stop
        if (question->answer && end != Stopped) continue;
        question->answer = end;
        question->loop.quit();
    }
}

ShopQuestions::Kind ShopQuestions::current() const
{
    Kind kind = None;
    foreach (const Question *question, m_questions)
        if (!question->answer && kind != Error) kind = question->kind;
    return kind;
}
