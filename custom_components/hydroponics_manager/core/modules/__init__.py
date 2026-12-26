"""Function modules A..M. Module A is always active; the others can be enabled individually."""

from __future__ import annotations

from .a_facility import FacilityModule
from .b_planting_planning import PlantingPlanningModule
from .base import FunctionModule, ModuleContext, ModuleInfo, Stage
from .c_season_climate import SeasonClimateModule
from .d_nutrient_tank import NutrientTankModule
from .e_lighting import LightingModule
from .f_reminders import RemindersModule
from .g_monitoring_safety import MonitoringSafetyModule
from .h_propagation_seeds import PropagationSeedsModule
from .i_evaluation_yield import EvaluationYieldModule
from .j_operation_planning import OperationPlanningModule
from .k_geometry_shading import GeometryShadingModule
from .l_heat_energy import HeatEnergyModule
from .m_feedback_trust import FeedbackTrustModule

#: All modules, keyed by their code.
ALL_MODULES: dict[str, type[FunctionModule]] = {
    cls.info.code: cls
    for cls in (
        FacilityModule,
        PlantingPlanningModule,
        SeasonClimateModule,
        NutrientTankModule,
        LightingModule,
        RemindersModule,
        MonitoringSafetyModule,
        PropagationSeedsModule,
        EvaluationYieldModule,
        OperationPlanningModule,
        GeometryShadingModule,
        HeatEnergyModule,
        FeedbackTrustModule,
    )
}

__all__ = ["ALL_MODULES", "FunctionModule", "ModuleContext", "ModuleInfo", "Stage"]
