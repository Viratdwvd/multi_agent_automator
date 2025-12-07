from agents import ResearchAgent, AnalysisAgent, WriterAgent
from fact_check import fact_check_pipeline

class Orchestrator:
    def __init__(self):
        self.research = ResearchAgent()
        self.analysis = AnalysisAgent()
        self.writer = WriterAgent()

    def run(self, topic: str):
        research_results = self.research.search(topic)
        # ✅ Only pass research_results (NO topic here)
        insights = self.analysis.summarize_research(research_results)
        report_md = self.writer.make_report(insights)
        factcheck = fact_check_pipeline(report_md, research_results)

        return {
            "research_results": research_results,
            "insights": insights,          # this is a JSON STRING
            "report_md": report_md,
            "fact_check": factcheck,
        }
