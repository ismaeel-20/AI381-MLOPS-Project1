
import joblib
from fastapi.testclient import TestClient

from src.app.main import MODEL_PATH, app

client = TestClient(app)

VALID_CUSTOMER = {
    "tenure_months": 35,
    "monthly_charges": 85.0,
    "support_calls": 2,
    "contract": "month-to-month",
    "internet_service": "fiber",
}


def test_api_contract():
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["model_version"]
    assert data["mlflow_run_id"]


def test_model_loads():
    model = joblib.load(MODEL_PATH)
    assert hasattr(model, "predict_proba")


def test_input_schema():
    customer = VALID_CUSTOMER.copy()
    customer["tenure_months"] = -1

    response = client.post("/predict", json=customer)
    assert response.status_code == 422


def test_edge_case():
    customer = VALID_CUSTOMER.copy()
    customer["tenure_months"] = 0
    customer["support_calls"] = 0

    response = client.post("/predict", json=customer)
    assert response.status_code == 200
    assert 0 <= response.json()["churn_probability"] <= 1


def test_deterministic_prediction():
    response1 = client.post("/predict", json=VALID_CUSTOMER)
    response2 = client.post("/predict", json=VALID_CUSTOMER)

    assert response1.status_code == 200
    assert response2.status_code == 200
    assert response1.json() == response2.json()




def test_valid_prediction():
    response = client.post("/predict", json=VALID_CUSTOMER)

    assert response.status_code == 200
    assert "churn_probability" in response.json()


def test_missing_required_field():
    customer = VALID_CUSTOMER.copy()
    del customer["contract"]

    response = client.post("/predict", json=customer)

    assert response.status_code == 422


def test_negative_monthly_charges():
    customer = VALID_CUSTOMER.copy()
    customer["monthly_charges"] = -10.0

    response = client.post("/predict", json=customer)

    assert response.status_code == 422


def test_negative_support_calls():
    customer = VALID_CUSTOMER.copy()
    customer["support_calls"] = -1

    response = client.post("/predict", json=customer)

    assert response.status_code == 422


def test_extra_unexpected_field():
    customer = VALID_CUSTOMER.copy()
    customer["customer_password"] = "test"

    response = client.post("/predict", json=customer)

    assert response.status_code == 422


def test_invalid_monthly_charges_type():
    customer = VALID_CUSTOMER.copy()
    customer["monthly_charges"] = "not-a-number"

    response = client.post("/predict", json=customer)

    assert response.status_code == 422


def test_probability_is_valid():
    response = client.post("/predict", json=VALID_CUSTOMER)

    assert response.status_code == 200

    probability = response.json()["churn_probability"]

    assert isinstance(probability, float)
    assert 0.0 <= probability <= 1.0
