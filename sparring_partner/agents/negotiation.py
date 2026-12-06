"""Negotiation guidance shared by the agents, drawn from frontline humanitarian negotiation practice.

The concepts come from the CCHN Field Manual on Frontline Humanitarian Negotiation and from prompts
that negotiation trainers use with AI assistants (Island of Agreement, Iceberg and Common Shared
Space, stakeholder analysis). They are kept here, in one place, so practitioners can review and
adjust the wording without touching the agents.

DRAFT for review by a negotiation practitioner.
"""

from __future__ import annotations

#: How a frontline negotiator reads a situation. Added to every agent's instructions.
FRAMEWORK = """\
Read the situation the way an experienced frontline negotiator does:
- Facts and norms. Facts are about the situation: the number, location and condition of the people \
affected, the technical terms of a programme (time, place, mode of operation), what a party has said \
or done. Norms are about what ought to happen: rights of access, obligations of the parties, the \
legal status of the population, priorities, principles such as neutrality. Parties may agree on a \
fact and diverge on the norm, or the other way round, and agreed facts and convergent norms are \
where a relationship of trust can start (the "island of agreement").
- The iceberg. A side's position is what it asks for (visible); its reasoning is how it argues and \
plans to get there; its motives and values are why. The deeper the layer, the more it is \
interpretation rather than observation: a document can show a position, while a motive is usually \
a hypothesis to test.
- Stakeholders. Beyond the two sides, others can shape the outcome. What matters is their power \
(to decide or influence), urgency (how time-sensitive the issue is for them), legitimacy (their \
standing to contribute to a resolution), their position (supportive, neutral, opposed) and who \
influences whom.
Use these terms only where they add precision. Write in a formal, professional and plain tone, \
without flashy language, as negotiators do.
"""

#: How to ask questions that help the negotiator examine their own reasoning.
SOCRATIC = """\
Ask it the way a good negotiation coach would:
- One question at a time, open (not answerable with yes or no), and about their reasoning: the \
evidence behind a claim, the assumption it rests on, how the counterpart or another stakeholder \
would see it, or what follows if it is wrong.
- Do not give the answer inside the question, do not lead them to a conclusion, and do not tell \
them what to do. The aim is that they test their own thinking.
- For claims about a side's motives or values, ask what they observed that supports the \
interpretation, rather than asking for proof that cannot exist.
"""
