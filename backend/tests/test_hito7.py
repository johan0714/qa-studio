import os

from fastapi.testclient import TestClient


def test_validation_bench_measures_real_engine_honestly_and_records_history(
    client: TestClient,
) -> None:
    reg = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={
            "email": "bench@qastudio.example",
            "full_name": "Bench Runner",
            "password": "StrongPassword!123",
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    run_resp = client.post("/api/v1/validation-bench/run", headers=headers)
    assert run_resp.status_code == 201
    body = run_resp.json()
    assert body["seeded_bugs_total"] == 5
    # El motor real detecta SEED-001 (F6) y SEED-003 (F8/F9), y omite honestamente 3 bugs sin sondas a mano
    assert body["detected_true_positives"] == 2
    assert body["missed_false_negatives"] == 3
    assert body["false_positives"] == 0
    assert body["metrics_json"]["precision"] == 1.0
    assert body["metrics_json"]["recall"] == 0.4

    history = client.get("/api/v1/validation-bench/runs", headers=headers)
    assert history.status_code == 200
    assert len(history.json()) == 1
    assert history.json()[0]["id"] == body["id"]
