import subprocess
import sys
import json
import os
from datetime import datetime

STATE_FILE = "AGENTS_STATE.json"

class AgentOrchestrator:
    def __init__(self):
        self.load_state()

    def load_state(self):
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, 'r', encoding='utf-8') as f:
                self.state = json.load(f)
        else:
            self.state = {"tasks": [], "active_project": "Default"}

    def save_state(self):
        self.state["last_update"] = datetime.now().isoformat()
        with open(STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(self.state, f, indent=2, ensure_ascii=False)

    def add_task(self, description, agent, status="pending"):
        task_id = len(self.state.get("tasks", [])) + 1
        task = {
            "id": task_id,
            "description": description,
            "assigned_to": agent,
            "status": status,
            "created_at": datetime.now().isoformat()
        }
        if "tasks" not in self.state:
            self.state["tasks"] = []
        self.state["tasks"].append(task)
        self.save_state()
        return task_id

    def update_task_status(self, task_id, status):
        for task in self.state.get("tasks", []):
            if task["id"] == task_id:
                task["status"] = status
                break
        self.save_state()

    def call_claude(self, prompt):
        print(f"--- Calling Claude Code for task: {prompt[:50]}... ---")
        task_id = self.add_task(prompt, "Claude", "running")
        try:
            # Используем --yes для неинтерактивного режима, если это возможно
            # Внимание: Claude Code может требовать подтверждения для опасных команд
            cmd = ["claude", prompt, "--yes"]
            result = subprocess.run(cmd, capture_output=False, shell=True)
            self.update_task_status(task_id, "completed" if result.returncode == 0 else "failed")
            return result.returncode == 0
        except Exception as e:
            print(f"Error calling Claude: {e}")
            self.update_task_status(task_id, "error")
            return False

    def call_opencode(self, prompt):
        print(f"--- Calling OpenCode for task: {prompt[:50]}... ---")
        task_id = self.add_task(prompt, "OpenCode", "running")
        try:
            cmd = ["opencode", "run", prompt]
            result = subprocess.run(cmd, capture_output=False, shell=True)
            self.update_task_status(task_id, "completed" if result.returncode == 0 else "failed")
            return result.returncode == 0
        except Exception as e:
            print(f"Error calling OpenCode: {e}")
            self.update_task_status(task_id, "error")
            return False

    def route_and_execute(self, query):
        query_lower = query.lower()
        
        if "рефактор" in query_lower or "архитектур" in query_lower or "claude" in query_lower:
            return self.call_claude(query)
        elif "браузер" in query_lower or "открой" in query_lower or "opencode" in query_lower:
            return self.call_opencode(query)
        else:
            print(f"Task remains for Gemini (Current Context): {query}")
            self.add_task(query, "Gemini", "manual_execution_needed")
            return True

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python agent_orchestrator.py 'Your task here'")
        sys.exit(1)
    
    orchestrator = AgentOrchestrator()
    orchestrator.route_and_execute(" ".join(sys.argv[1:]))
