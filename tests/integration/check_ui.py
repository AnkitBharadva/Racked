"""Exercise the Streamlit session switch with the real app and a fixture API."""

import json
import os
import sys
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

SALARY = "$88,000"


def request(_self, method, url, headers, **kwargs):
    user = headers.get("Authorization", "").removeprefix("Bearer ")
    if method == "POST" and url.endswith("/auth/login"):
        payload = {"access_token": kwargs["json"]["username"]}
    elif url.endswith("/auth/me"):
        payload = {"user_id": user, "tenant_id": "acme", "clearance": 3,
                   "role": "uploader" if user == "alice" else "reader", "groups": []}
    elif url.endswith("/query"):
        assert user == "alice"
        payload = {"answer": f"Annual salary is {SALARY}. [S1]", "degraded": False, "citations": [{
            "source_id": "S1", "source_name": "hr_salaries.pdf", "locator": "p.1 bbox",
            "locations": [{"page": 1, "bbox": [0, 0, 100, 100]}], "bbox_unit": "pt",
            "machine_read": False, "snippet": f"Sam Rivera | {SALARY}",
        }]}
    else:
        raise AssertionError(url)
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(payload).encode()
    return response


def main(path):
    with patch.dict(os.environ, {"RACKED_DEMO_SWITCH": "0", "DEMO_PASSWORD": "fixture"}):
        prod = AppTest.from_file(path).run()
        assert not prod.exception and all(button.key != "demo_switch" for button in prod.button)
    with patch.dict(os.environ, {"RACKED_DEMO_SWITCH": "1", "DEMO_PASSWORD": "fixture"}), patch(
        "requests.Session.request", request,
    ):
        test = AppTest.from_file(path).run()
        test.button(key="demo_switch").click().run()
        test.chat_input(key="ask").set_value("What is Sam Rivera's salary?").run()
        assert not test.exception
        assert any(SALARY in element.value for element in test.text)
        assert any("hr_salaries.pdf" in element.value for element in test.text)
        test.selectbox(key="demo_account").select("bob")
        test.button(key="demo_switch").click().run()
        assert not test.exception
        assert test.session_state["profile"]["user_id"] == "bob"
        assert not test.session_state["history"] and not test.chat_message
        assert all(SALARY not in element.value for element in test.text)
        assert all("hr_salaries.pdf" not in element.value for element in test.text)
        assert "Upload" not in test.radio(key="view").options
        test.button(key="sign_out").click().run()
        assert "token" not in test.session_state and not test.chat_message
    print("Streamlit cleared answers and citations on switch and sign-out.")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "frontend/app.py")
