
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage
from database import repo
from datetime import datetime
from agents.llm import get_llm
llm = get_llm()


def _now():
    return datetime.utcnow().isoformat() + "Z"


def build_conversation_messages(session: dict) -> list:
    """Build LangChain message history from a saved session (a dict from repo)."""
    messages = []

    # System prompt with full context
    system_content = f"""You are a QA expert assistant helping debug a test failure.

ORIGINAL TEST FAILURE CONTEXT:
- Framework: {session['framework']}
- Classification: {session['classification']}
- Logs: {session['initial_logs']}
- Description: {session['initial_description']}
- Code: {session['initial_code']}

You are continuing a conversation about this specific test failure.
Remember all previous messages and provide contextual help.
If the user says they applied a fix and got a new error,
analyze the NEW error in context of the ORIGINAL problem.
Give specific, actionable answers — not generic advice."""

    messages.append(SystemMessage(content=system_content))

    # Add conversation history
    for msg in (session['messages'] or []):
        if msg['role'] == 'user':
            messages.append(HumanMessage(content=msg['content']))
        elif msg['role'] == 'assistant':
            messages.append(AIMessage(content=msg['content']))

    return messages


def handle_followup(session_id: str, user_message: str) -> dict:
    """Handle a followup message in an existing conversation"""
    session = repo.get_session(session_id)
    if not session:
        return {"error": "Session not found", "session_id": session_id}

    print(f"--- CONVERSATION AGENT: session {session_id[:8]}... ---")
    print(f"User: {user_message[:100]}...")

    # History so far + the new question (sent to the LLM once)
    llm_messages = build_conversation_messages(session)
    llm_messages.append(HumanMessage(content=user_message))

    # Get AI response
    response = llm.invoke(llm_messages)
    ai_response = response.content.strip()

    print(f"AI response: {ai_response[:100]}...")

    # Save both messages to the history
    messages = session['messages'] + [
        {"role": "user", "content": user_message, "timestamp": _now()},
        {"role": "assistant", "content": ai_response, "timestamp": _now()},
    ]

    # Check if resolved
    is_resolved = any(word in user_message.lower() for word in
                      ['solved', 'fixed', 'working', 'resolved', 'thanks', 'thank you'])

    repo.update_session(session_id, messages=messages, is_resolved=is_resolved)

    return {
        "session_id": session_id,
        "response": ai_response,
        "is_resolved": is_resolved,
        "message_count": len(messages),
        "framework": session['framework'],
        "classification": session['classification']
    }


def create_session(
    user_id: str,
    logs: str,
    description: str,
    code: str,
    classification: str,
    framework: str,
    initial_response: str,
    project_id: str = None
) -> str:
    """Create new conversation session after initial analysis"""
    return repo.create_session(
        user_id=user_id,
        project_id=project_id,
        logs=logs,
        description=description,
        code=code,
        classification=classification,
        framework=framework,
        messages=[{"role": "assistant", "content": initial_response, "timestamp": _now()}],
    )


def get_session_history(session_id: str) -> dict:
    """Get full conversation history for a session"""
    session = repo.get_session(session_id)
    if not session:
        return {"error": "Session not found"}

    return {
        "session_id": session_id,
        "framework": session['framework'],
        "classification": session['classification'],
        "is_resolved": session['is_resolved'],
        "message_count": len(session['messages']),
        "messages": session['messages'],
        "created_at": session['created_at'],
        "updated_at": session['updated_at']
    }


def get_user_sessions(user_id: str) -> list:
    """Get the latest sessions for a user"""
    return [
        {
            "session_id": s['id'],
            "framework": s['framework'],
            "classification": s['classification'],
            "is_resolved": s['is_resolved'],
            "message_count": len(s['messages']),
            "created_at": s['created_at']
        }
        for s in repo.list_sessions(user_id, limit=20)
    ]