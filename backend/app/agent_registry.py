"""Importing this module registers every agent and orchestrator workflow in agents.base.REGISTRY."""

from app.agents import (  # noqa: F401
    application_agents, comm_agents, discovery_agents, profile_agents, research_agents,
)
from app.orchestrator import workflows  # noqa: F401
