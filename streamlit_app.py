import os
import json
import streamlit as st
from dotenv import load_dotenv

from orchestrator import Orchestrator

# Load .env if present
load_dotenv()

st.set_page_config(
    page_title="Multi-Agent Workflow Automator",
    layout="wide"
)

st.title("Multi-Agent Workflow Automator")
st.caption("Research → Analysis → Report → Fact-check (Gemini + tools)")

# Topic input
topic = st.text_input(
    "Enter topic",
    "India electric vehicle market 2024"
)

run_button = st.button("Run Multi-Agent Workflow 🚀")

if run_button and topic.strip():
    orch = Orchestrator()

    with st.spinner("Running agents (research, analysis, writing, fact-check)..."):
        result = orch.run(topic.strip())

    # Unpack orchestrator result
    report_md = result.get("report_md", "")
    fact_check = result.get("fact_check", "")
    research_results = result.get("research_results", [])
    raw_insights = result.get("insights", "")

    # ---- Parse insights (JSON string -> dict) ----
    if isinstance(raw_insights, str) and raw_insights.strip():
        try:
            insights = json.loads(raw_insights)
        except Exception:
            # If model returned non-JSON or slightly invalid JSON
            insights = {"raw": raw_insights}
    else:
        insights = raw_insights or {}

    # Layout: 3 columns (research, insights, report), and fact-check below
    col1, col2, col3 = st.columns([1.1, 1, 1.5])

    # --- COLUMN 1: Research snippets ---
    with col1:
        st.subheader("🔎 Research Snippets")
        if not research_results:
            st.write("No research results found.")
        else:
            for i, r in enumerate(research_results, start=1):
                title = r.get("title", "No title")
                snippet = r.get("snippet", "")
                link = r.get("link", "")
                if link:
                    st.markdown(f"**{i}. [{title}]({link})**")
                else:
                    st.markdown(f"**{i}. {title}**")
                if snippet:
                    st.write(snippet)
                st.markdown("---")

    # --- COLUMN 2: Raw insights (JSON) ---
    with col2:
        st.subheader("🧠 Insights (JSON)")
        if insights:
            st.json(insights)
        else:
            st.write("No structured insights available.")

    # --- COLUMN 3: Final report (Markdown) ---
    with col3:
        st.subheader("📝 Final Report (Markdown)")
        if report_md:
            st.markdown(report_md)
        else:
            st.write("No report generated.")

    st.markdown("---")

    # --- FACT CHECK SECTION ---
    st.subheader("✅ Fact-Check Summary")
    if fact_check:
        st.text(fact_check)
    else:
        st.write("No fact-check output.")

    # --- PDF Download ---
        # --- PDF Download (ReportLab, no WeasyPrint) ---
    if report_md:
        from io import BytesIO
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas

            def simple_pdf_from_markdown(md_text: str) -> bytes:
                """
                Very simple PDF renderer:
                - Converts markdown to plain lines
                - Writes them into a single-page PDF
                """
                buffer = BytesIO()
                c = canvas.Canvas(buffer, pagesize=A4)
                width, height = A4

                # Basic text object
                textobject = c.beginText(40, height - 40)
                textobject.setFont("Helvetica", 11)

                for raw_line in md_text.splitlines():
                    # Optionally strip markdown symbols (#, *, etc.) for prettier PDF
                    line = raw_line.replace("#", "").replace("*", "").strip()
                    if not line:
                        line = " "
                    textobject.textLine(line)

                    # Simple page overflow handling
                    if textobject.getY() < 40:
                        c.drawText(textobject)
                        c.showPage()
                        textobject = c.beginText(40, height - 40)
                        textobject.setFont("Helvetica", 11)

                c.drawText(textobject)
                c.showPage()
                c.save()
                buffer.seek(0)
                return buffer.read()

            pdf_bytes = simple_pdf_from_markdown(report_md)

            st.download_button(
                label="Download Report as PDF 📄",
                data=pdf_bytes,
                file_name="multi_agent_report.pdf",
                mime="application/pdf",
            )
        except Exception as e:
            st.warning(
                "PDF generation failed even with the fallback method. "
                "You can still copy the Markdown above manually.\n\n"
                f"Error: {e}"
            )
