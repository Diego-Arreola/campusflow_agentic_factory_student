from google.adk.agents.parallel_agent import ParallelAgent
from google.adk.agents.sequential_agent import SequentialAgent

from .agents import intake_agent, planner_agent, reviewer_agent, security_agent

planning_pipeline = SequentialAgent(
    name="PlanningPipeline",
    description="Read-only Intake -> Planning phase.",
    sub_agents=[intake_agent, planner_agent],
)

independent_review_pipeline = ParallelAgent(
    name="IndependentReviewPipeline",
    description="Runs software review and security review independently.",
    sub_agents=[reviewer_agent, security_agent],
)

def run_intake_with_gate(context, state):
    """
    Función de control para evaluar si el Intake permitió el paso o si exige una detención
    (Human Gate 1).
    """
    # 1. Ejecutar el Intake Agent
    intake_agent.run(context, state)

    # 2. Revisar el reporte generado o la salida del intake
    report_content = state.get("intake_report", "")

    # 3. Condición de parada si hay ambigüedad o falta de requisitos claros (ej. CR-005)
    if "HUMAN_CLARIFICATION_REQUIRED" in report_content or "ambiguous" in report_content.lower():
        print(
            "[STOPPED] Human Gate 1 activado: Requerimiento ambiguo o carente de lógica "
            "determinista."
        )
        state["pipeline_status"] = "STOPPED_FOR_CLARIFICATION"
        return False  # Retornar falso detiene el avance hacia el Planner

    print("[PROCEED] Intake aprobado. Avanzando a la fase de planeación técnica...")
    return True