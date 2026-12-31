from django.urls import path
from .views import BehavioralSignalListCreateView, WellbeingAPI, behavioral_fingerprint, behavioral_stress

urlpatterns = [
    path("", BehavioralSignalListCreateView.as_view()),
    path("fingerprint/", behavioral_fingerprint, name="behavioral_fingerprint"),
    path("wellbeing/", WellbeingAPI.as_view()),
    path("stress/", behavioral_stress, name="behavioral_stress"),
]
