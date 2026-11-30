from data.generate_synthetic_data import generate
from services.ml.feature_engineering import FEATURES
from services.ml.explainability import explain_risk
from services.ml.recommendations import recommend

def test_synthetic_dataset_shape_and_target():
    df=generate(1400,42)
    assert df.shape==(1400,23)
    assert set(df.at_risk.unique())=={0,1}
    assert list(df.columns[:-1])==FEATURES

def test_generator_reproducible():
    assert generate(100,7).equals(generate(100,7))

def test_feature_schema_has_22_features():
    assert len(FEATURES)==22 and len(set(FEATURES))==22

def test_explanations_flag_low_performance():
    findings=explain_risk({"min_score":20,"avg_score":30,"pass_rate":0.1})
    assert any(x["feature"]=="min_score" for x in findings)

def test_recommendations_are_nonempty():
    assert recommend({"avg_score":20,"completion_rate":0})

def test_recommendations_encourage_maintenance():
    assert "Maintain" in recommend({})[0]
