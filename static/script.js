// ============================================================
// TRUTHLENS 4.0 - FRONTEND
// Wikidata, published fact-checks and Wikipedia are displayed
// as separate source types.
// ============================================================

const newsText = document.getElementById("newsText");
const charCount = document.getElementById("charCount");
const clearBtn = document.getElementById("clearBtn");
const analyseBtn = document.getElementById("analyseBtn");
const resultPanel = document.getElementById("resultPanel");
const factCheckBtn = document.getElementById("factCheckBtn");
const factCheckResults = document.getElementById("factCheckResults");

function makeElement(tag, className = "", text = "") {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
}

function safeExternalLink(parent, url, label) {
    if (!url) return;

    try {
        const parsed = new URL(url);
        if (!["https:", "http:"].includes(parsed.protocol)) return;

        const link = makeElement("a", "", label);
        link.href = parsed.href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        parent.appendChild(link);
    } catch (_) {
        // Ignore invalid source URLs.
    }
}

function sectionHeading(parent, text) {
    parent.appendChild(makeElement("h3", "", text));
}

function showError(panel, message) {
    if (!panel) return;
    panel.hidden = false;
    panel.classList.add("error");
    panel.textContent = message;
}

function renderClaimAssessments(data) {
    const section = makeElement("section", "claim-assessments");
    sectionHeading(section, "Claim-by-Claim Assessment");

    const assessments = Array.isArray(data.claim_assessments)
        ? data.claim_assessments
        : [];

    if (!assessments.length) {
        section.appendChild(makeElement(
            "p",
            "",
            "No individual claim assessments were returned."
        ));
        return section;
    }

    assessments.forEach(item => {
        const card = makeElement("article", "fact-check-card");
        card.appendChild(makeElement("p", "claim-text", item.claim || "Claim"));
        card.appendChild(makeElement(
            "strong",
            "claim-verdict",
            item.verdict || "UNVERIFIED"
        ));
        card.appendChild(makeElement("p", "", item.reason || ""));
        section.appendChild(card);
    });

    return section;
}

function renderEvidenceNotes(data) {
    const section = makeElement("section", "evidence-notes");
    sectionHeading(section, "Evidence Used");

    const notes = Array.isArray(data.evidence_notes) ? data.evidence_notes : [];
    if (!notes.length) {
        section.appendChild(makeElement(
            "p",
            "",
            "No additional evidence notes were supplied. See the source sections below."
        ));
    } else {
        notes.forEach(note => {
            section.appendChild(makeElement("p", "", "• " + note));
        });
    }

    const limitations = Array.isArray(data.limitations) ? data.limitations : [];
    if (limitations.length) {
        sectionHeading(section, "Limitations");
        limitations.forEach(item => {
            section.appendChild(makeElement("p", "", "• " + item));
        });
    }

    return section;
}

function renderWikidataResults(results) {
    if (!Array.isArray(results) || results.length === 0) return null;

    const section = makeElement("section", "wikidata-results");
    sectionHeading(section, "Structured Data Check — Wikidata");

    results.forEach(item => {
        const card = makeElement("article", "fact-check-card");
        card.appendChild(makeElement("h4", "", item.source_title || "Current capital data"));
        card.appendChild(makeElement("p", "", "Claim: " + (item.claim || "Not provided")));
        card.appendChild(makeElement("p", "", "Result: " + (item.verdict || "UNVERIFIED")));
        card.appendChild(makeElement(
            "p",
            "",
            "Claimed capital: " + (item.claimed_capital || "Not provided")
        ));
        card.appendChild(makeElement(
            "p",
            "",
            "Current capital recorded: " + (
                Array.isArray(item.current_capitals)
                    ? item.current_capitals.join(", ")
                    : "Not available"
            )
        ));
        card.appendChild(makeElement("p", "", item.explanation || ""));
        card.appendChild(makeElement(
            "p",
            "result-disclaimer",
            "Checked against Wikidata property P36 (capital). Historical statements with an end date are excluded."
        ));
        if (item.checked_on) {
            card.appendChild(makeElement("p", "", "Checked on: " + item.checked_on));
        }
        safeExternalLink(card, item.source_url, "Open Wikidata source");
        section.appendChild(card);
    });

    return section;
}

function renderWikipedia(results) {
    if (!Array.isArray(results) || results.length === 0) return null;

    const section = makeElement("section", "wikipedia-results");
    sectionHeading(section, "Wikipedia Background Sources");

    results.forEach(item => {
        const card = makeElement("article", "wikipedia-card");
        card.appendChild(makeElement("h4", "", item.title || "Background article"));

        if (item.matched_claim) {
            card.appendChild(makeElement(
                "p",
                "source-context",
                "Background for: " + item.matched_claim
            ));
        }

        card.appendChild(makeElement("p", "", item.extract || ""));
        safeExternalLink(card, item.url, "Read Wikipedia background");
        section.appendChild(card);
    });

    section.appendChild(makeElement(
        "p",
        "result-disclaimer",
        "Wikipedia is background information. It is not an independent published fact-check or definitive proof."
    ));

    return section;
}

function renderGoogleFactChecks(results, warnings = []) {
    const section = makeElement("section", "google-fact-check-results");
    sectionHeading(section, "Published Google Fact-Check Results");

    const relevant = (Array.isArray(results) ? results : [])
        .filter(item => item.is_relevant_match && item.source_type === "Published fact-check");

    if (!relevant.length) {
        section.appendChild(makeElement(
            "p",
            "",
            "No sufficiently relevant published fact-check was found. This does not mean the claim is true."
        ));
    } else {
        relevant.forEach(item => {
            const card = makeElement("article", "fact-check-card");
            card.appendChild(makeElement("h4", "", item.title || "Fact-check review"));
            card.appendChild(makeElement(
                "p",
                "",
                "Reviewed claim: " + (item.claim || "Not provided")
            ));
            card.appendChild(makeElement(
                "p",
                "",
                "Rating: " + (item.rating || "Not provided")
            ));
            card.appendChild(makeElement(
                "p",
                "",
                "Publisher: " + (item.publisher || "Unknown")
            ));
            if (item.review_date) {
                card.appendChild(makeElement("p", "", "Review date: " + item.review_date));
            }
            safeExternalLink(card, item.url, "Read published fact-check");
            section.appendChild(card);
        });
    }

    (Array.isArray(warnings) ? warnings : []).forEach(warning => {
        section.appendChild(makeElement("p", "fact-check-warning", warning));
    });

    section.appendChild(makeElement(
        "p",
        "result-disclaimer",
        "These are published reviews found through the Google Fact Check API. Similar wording alone does not prove that two claims are identical."
    ));

    return section;
}

function displayGoogleSection(section) {
    if (factCheckResults) {
        factCheckResults.innerHTML = "";
        factCheckResults.style.display = "block";
        factCheckResults.appendChild(section);
    } else if (resultPanel) {
        resultPanel.appendChild(section);
    }
}

function displayVerification(data) {
    resultPanel.innerHTML = "";
    resultPanel.classList.remove("error");

    const prediction = data.prediction || "UNAVAILABLE";
    const isFake = prediction === "LIKELY FAKE";

    const predictionCard = makeElement(
        "div",
        "result-heading " + (isFake ? "fake" : "real")
    );
    predictionCard.appendChild(makeElement("div", "result-icon", isFake ? "!" : "✓"));

    const predictionDetails = makeElement("div");
    predictionDetails.appendChild(makeElement("div", "result-label", prediction));
    predictionDetails.appendChild(makeElement(
        "div",
        "result-subtitle",
        "Machine-learning prediction (not proof)"
    ));
    predictionCard.appendChild(predictionDetails);
    resultPanel.appendChild(predictionCard);

    const confidence = Number(data.confidence);
    if (Number.isFinite(confidence) && confidence >= 0 && confidence <= 100) {
        const row = makeElement("div", "confidence-row");
        row.appendChild(makeElement("span", "", "Model confidence"));
        row.appendChild(makeElement("strong", "", confidence.toFixed(2) + "%"));
        resultPanel.appendChild(row);

        const track = makeElement("div", "confidence-track");
        const fill = makeElement("div", "confidence-fill");
        fill.style.width = confidence + "%";
        track.appendChild(fill);
        resultPanel.appendChild(track);
    }

    const verdict = data.verdict || "UNVERIFIED";
    const finalCard = makeElement("div", "final-assessment");
    finalCard.appendChild(makeElement("h3", "", "TRUTHLENS FINAL ASSESSMENT"));
    finalCard.appendChild(makeElement(
        "h2",
        "verdict-" + verdict.toLowerCase().replace(/\s+/g, "-"),
        verdict
    ));
    finalCard.appendChild(makeElement(
        "p",
        "",
        data.summary || "The available evidence does not support a clear conclusion."
    ));
    finalCard.appendChild(makeElement(
        "p",
        "result-disclaimer",
        "The final verdict is based on the evidence listed below, not on the machine-learning prediction."
    ));
    resultPanel.appendChild(finalCard);

    resultPanel.appendChild(renderClaimAssessments(data));
    resultPanel.appendChild(renderEvidenceNotes(data));

    const wikidataSection = renderWikidataResults(data.wikidata_results || []);
    if (wikidataSection) resultPanel.appendChild(wikidataSection);

    const wikipediaSection = renderWikipedia(data.wikipedia_results || []);
    if (wikipediaSection) resultPanel.appendChild(wikipediaSection);

    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    if (warnings.length) {
        const warningSection = makeElement("section", "verification-warnings");
        sectionHeading(warningSection, "Search Warnings");
        warnings.forEach(warning => {
            warningSection.appendChild(makeElement("p", "", "• " + warning));
        });
        resultPanel.appendChild(warningSection);
    }

    displayGoogleSection(renderGoogleFactChecks(data.fact_checks || []));
}

async function postJSON(url, text) {
    const response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text })
    });

    let data;
    try {
        data = await response.json();
    } catch (_) {
        throw new Error("The server returned an unreadable response.");
    }

    if (!response.ok) {
        throw new Error(data.error || "The request failed.");
    }

    return data;
}

// Character counter
if (newsText && charCount) {
    newsText.addEventListener("input", () => {
        charCount.textContent = `${newsText.value.length.toLocaleString()} / 12,000 characters`;
    });
}

// Clear all current results
if (clearBtn && newsText) {
    clearBtn.addEventListener("click", () => {
        newsText.value = "";
        if (charCount) charCount.textContent = "0 / 12,000 characters";

        if (resultPanel) {
            resultPanel.hidden = true;
            resultPanel.innerHTML = "";
            resultPanel.classList.remove("error");
        }

        if (factCheckResults) {
            factCheckResults.innerHTML = "";
            factCheckResults.style.display = "none";
        }

        newsText.focus();
    });
}

// Main verification
if (analyseBtn && newsText && resultPanel) {
    analyseBtn.addEventListener("click", async () => {
        const text = newsText.value.trim();

        resultPanel.hidden = false;
        resultPanel.classList.remove("error");
        resultPanel.innerHTML = "";

        if (factCheckResults) {
            factCheckResults.innerHTML = "";
            factCheckResults.style.display = "none";
        }

        if (text.length < 30) {
            showError(resultPanel, "Please enter at least 30 characters.");
            return;
        }
        if (text.length > 12000) {
            showError(resultPanel, "Please keep the text under 12,000 characters.");
            return;
        }

        analyseBtn.disabled = true;
        const originalText = analyseBtn.textContent;
        analyseBtn.textContent = "Verifying...";
        resultPanel.textContent = "TruthLens is checking the available evidence. Please wait...";

        try {
            const data = await postJSON("/api/verify", text);
            displayVerification(data);
        } catch (error) {
            showError(resultPanel, "Unable to complete verification: " + error.message);
        } finally {
            analyseBtn.disabled = false;
            analyseBtn.textContent = originalText || "Analyse news";
        }
    });
}

// Standalone source-check button, if the page contains one
if (factCheckBtn && newsText && factCheckResults) {
    factCheckBtn.addEventListener("click", async () => {
        const text = newsText.value.trim();
        if (text.length < 30) {
            alert("Please enter at least 30 characters of news.");
            return;
        }

        factCheckBtn.disabled = true;
        const originalText = factCheckBtn.textContent;
        factCheckBtn.textContent = "Searching...";
        factCheckResults.style.display = "block";
        factCheckResults.textContent = "Checking structured data and published fact-checks...";

        try {
            const data = await postJSON("/api/fact-check", text);
            factCheckResults.innerHTML = "";

            const wikidataSection = renderWikidataResults(data.wikidata_results || []);
            if (wikidataSection) factCheckResults.appendChild(wikidataSection);

            factCheckResults.appendChild(
                renderGoogleFactChecks(data.results || [], data.warnings || [])
            );
        } catch (error) {
            showError(factCheckResults, "Unable to retrieve sources: " + error.message);
        } finally {
            factCheckBtn.disabled = false;
            factCheckBtn.textContent = originalText || "Verify with Fact Checks";
        }
    });
}

// Metrics dashboard
async function loadDashboard() {
    try {
        const response = await fetch("/api/metrics");
        if (!response.ok) throw new Error("Metrics request failed.");
        const data = await response.json();

        const setText = (id, value) => {
            const node = document.getElementById(id);
            if (node) node.textContent = value;
        };

        if (data.accuracy !== undefined) setText("accuracyValue", data.accuracy + "%");
        if (data.precision !== undefined) setText("precisionValue", data.precision + "%");
        if (data.recall !== undefined) setText("recallValue", data.recall + "%");
        if (data.f1_score !== undefined) setText("f1Value", data.f1_score + "%");
        if (data.test_articles !== undefined) {
            setText("testCount", Number(data.test_articles).toLocaleString() + " articles tested");
        }

        if (data.confusion_matrix && data.confusion_matrix.length >= 2) {
            setText("fakeFake", Number(data.confusion_matrix[0][0]).toLocaleString());
            setText("fakeReal", Number(data.confusion_matrix[0][1]).toLocaleString());
            setText("realFake", Number(data.confusion_matrix[1][0]).toLocaleString());
            setText("realReal", Number(data.confusion_matrix[1][1]).toLocaleString());
        }
    } catch (error) {
        console.error("TruthLens metrics:", error);
    }
}

loadDashboard();
