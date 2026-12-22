"""Questions about who signed one contract, found declined on a contract the app had not seen."""
import pytest

from src.agent.models import AgentRouteCategory
from src.agent.router import AgentRouter
from src.agent.tools import GetContractDetailsTool
from src.agent.models import ToolResult
from src.ingestion.extractor import ContractIntelligenceExtractor as E
from tests.test_extraction_generalisation import _doc
from src.catalog.catalog import ContractCatalog

OPENING = ('THIS AGREEMENT is made this 15 th day of July, 2010 ("Effective Date") by and between Acme, Inc, a Nevada '
           'Corporation whose address is 1 Main Drive ("Acme") and Northwind Care Organization (NWC) A Texas Corporation '
           'whose address is 9 South Road.')


@pytest.mark.parametrize("text,expected", [
    ("This Agreement shall be governed by the internal laws State of New York.", "New York"),
    ("This Agreement is governed by English law.", "England"),
    ("This Agreement shall be governed by California law.", "California"),
    ("The laws of the State of Florida shall govern this Agreement.", "Florida"),
    ("THIS CONTRACT SHALL BE IN ACCORDANCE WITH AND CONTROLLED BY THE LAWS OF THE STATE OF TEXAS.", "Texas"),
    ("Its validity shall be governed by the laws and judicial decisions of the State of Ohio.", "Ohio"),
])
def test_more_governing_law_wordings(text, expected):
    assert E().extract(_doc(text)).governing_law.normalized_value == expected


@pytest.mark.parametrize("text", [
    "Each party shall comply with the laws of the State of Texas.",
    "Acme is a company organized under New York law.",
    "The Texas office is governed by a board.",
])
def test_other_mentions_of_a_state_are_not_governing_law(text):
    assert not E().extract(_doc(text)).governing_law.is_found


def test_party_with_an_unquoted_short_name_is_found():
    names = [p.name for p in E().extract(_doc(OPENING)).parties]
    assert len(names) == 2 and names[1] == "Northwind Care Organization"


def _catalog():
    doc = _doc(OPENING)
    return ContractCatalog.from_runtime(documents={"d": doc}, intelligences={"d": E().extract(doc)})


@pytest.mark.parametrize("question", [
    "Who are the parties and when was this agreement signed?", "Who are the parties to this agreement?", "Who signed this contract?",
])
def test_parties_of_one_contract_are_read_from_the_contract(question):
    route, params = AgentRouter.route_query(question, catalog=_catalog())
    assert route == AgentRouteCategory.CONTRACT_DETAILS and params["document_id"] == "d"


def test_parties_across_contracts_still_use_the_lookup():
    route, _ = AgentRouter.route_query("Who are the parties to each contract?", catalog=_catalog())
    assert route == AgentRouteCategory.DIRECT_GRAPH


def test_the_opening_is_read_when_a_party_was_not_recognised():
    doc = _doc("Exhibit 7", "This letter of 3 May sets out what was agreed between Jo Bloggs and the store.", "Prices are listed below.")
    intel = E().extract(doc)
    assert len(intel.parties) < 2

    class Ctx:
        documents = {"d": doc}
    tool = GetContractDetailsTool({"d": intel})
    result: ToolResult = tool.execute(tool.input_schema(document_id="d"), Ctx())
    assert [r.block_id for r in result.evidence] == ["d_p001_b02"]
