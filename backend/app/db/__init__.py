"""Where Mentor's learner state actually lives.

Persistence and nothing else. Nothing in this package decides what to
teach, how to grade, when to adapt or what mastery means — those rules
belong to the agents, the learner model and the orchestrator, and moving
any of them behind a query would put educational logic somewhere it
could never be tested without a database.

The direction of dependency is one-way on purpose:

    orchestrator / services  ->  app.db  ->  PostgreSQL

Nothing here imports an agent, and nothing here calls Gemini.
"""
