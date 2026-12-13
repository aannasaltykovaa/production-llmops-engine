from datetime import datetime, timezone

policies = {
    "staging": "File a staging access ticket in the IT portal. Include your team and duration. Your manager must approve it.",
    "password": "Select Forgot password on the login page, follow the email link, and choose a new password.",
    "vacation": "Submit dates in the HR portal and wait for manager approval.",
}


def dispatch(name):
    if name == "clock":
        return datetime.now(timezone.utc).isoformat()
    if name == "status":
        return "Simulated service status: staging is healthy."
    return policies.get(
        name,
        "No matching runbook. Ask the user for the relevant service. Never invent company policy.",
    )
