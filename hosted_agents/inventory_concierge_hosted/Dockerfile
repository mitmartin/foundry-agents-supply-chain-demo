FROM python:3.12-slim

WORKDIR /app

COPY . user_agent/
WORKDIR /app/user_agent

RUN if [ -f requirements.txt ]; then \
        pip install --no-cache-dir -r requirements.txt; \
    else \
        echo "No requirements.txt found"; exit 1; \
    fi

# Foundry hosted agents listen on port 8088 — see
# https://learn.microsoft.com/azure/ai-foundry/agents/concepts/hosted-agents
EXPOSE 8088

CMD ["python", "main.py"]
