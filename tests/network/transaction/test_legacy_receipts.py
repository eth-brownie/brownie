"""Receipt formats must not turn failed historical transactions into successes."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from web3._utils.threads import Timeout as IPCTimeout
from web3.exceptions import ProviderConnectionError

from brownie._c_constants import HexBytes
from brownie.exceptions import RPCRequestError
from brownie.network.transaction import Status, TransactionReceipt

TXID = "0x1111111111111111111111111111111111111111111111111111111111111111"
ROOT = "0x2222222222222222222222222222222222222222222222222222222222222222"


@pytest.fixture
def receipt_case(monkeypatch):
    tx = TransactionReceipt.__new__(TransactionReceipt)
    tx.txid = TXID
    tx.sender = "0x3333333333333333333333333333333333333333"
    tx.receiver = "0x4444444444444444444444444444444444444444"
    tx.value = 1234567890000000000
    tx.nonce = 0
    tx.input = "0x"
    tx.gas_limit = 21000
    tx.status = Status.Pending
    tx._receipt_exc = None
    request = Mock(side_effect=AssertionError("Unexpected trace request"))
    monkeypatch.setattr(
        "brownie.network.transaction.web3",
        SimpleNamespace(provider=SimpleNamespace(make_request=request)),
    )
    receipt = {
        "blockNumber": 3500000,
        "transactionIndex": 4,
        "gasUsed": 21000,
        "logs": [],
        "effectiveGasPrice": 21000000000,
        "contractAddress": None,
    }
    return tx, receipt, request


@pytest.mark.parametrize("status", [0, 1])
@pytest.mark.parametrize("with_root", [False, True])
def test_explicit_status_needs_no_trace(receipt_case, status, with_root):
    tx, receipt, request = receipt_case
    receipt["status"] = status
    if with_root:
        receipt["root"] = ROOT
    tx._set_from_receipt(receipt)
    assert tx.status is Status(status)
    assert tx.gas_price == 21000000000
    assert tx.block_number == 3500000
    request.assert_not_called()


@pytest.mark.parametrize("failed, expected", [(False, Status.Confirmed), (True, Status.Reverted)])
def test_root_only_uses_execution_result(receipt_case, failed, expected):
    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    request.side_effect = None
    request.return_value = {"result": {"failed": failed, "structLogs": []}}
    tx._set_from_receipt(receipt)
    assert tx.status is expected
    assert tx.gas_used == tx.gas_limit == 21000
    request.assert_called_once_with(
        "debug_traceTransaction",
        (TXID, {"disableStorage": True, "disableStack": True, "enableMemory": False}),
    )


@pytest.fixture
def trace_root(receipt_case):
    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    receipt["blockHash"] = HexBytes("0x" + "12" * 32)
    root = {
        "traceAddress": [],
        "transactionHash": TXID,
        "blockHash": "0x" + "12" * 32,
        "blockNumber": receipt["blockNumber"],
        "transactionPosition": receipt["transactionIndex"],
        "action": {"callType": "call"},
        "type": "call",
        "result": {"output": "0x"},
    }
    return tx, receipt, request, root


@pytest.mark.parametrize("failed", [False, True])
def test_root_only_uses_transaction_trace_when_debug_unavailable(trace_root, failed):
    tx, receipt, request, root = trace_root
    if failed:
        root.pop("result")
        root["error"] = "Reverted"
    request.side_effect = [
        {"error": {"code": -32000, "message": "transaction not found"}},
        {"result": [root, {"traceAddress": [0], "error": "Reverted"}]},
    ]

    tx._set_from_receipt(receipt)

    assert tx.status is (Status.Reverted if failed else Status.Confirmed)
    assert [call.args[0] for call in request.call_args_list] == [
        "debug_traceTransaction",
        "trace_transaction",
    ]
    assert request.call_args.args[1] == (TXID,)


@pytest.mark.parametrize(
    "change",
    [
        {"transactionHash": "0x" + "ab" * 32},
        {"blockHash": "0x" + "ab" * 32},
        {"blockNumber": 3703216},
        {"transactionPosition": 3},
        {"traceAddress": [0]},
        {"error": ""},
        {"error": "Reverted"},
        {"result": {"output": "unavailable"}},
    ],
)
def test_root_only_rejects_unverified_transaction_trace(trace_root, change):
    tx, receipt, request, root = trace_root
    request.side_effect = [
        {"error": {"code": -32000, "message": "transaction not found"}},
        {"result": [{**root, **change}]},
    ]
    with pytest.raises(RPCRequestError, match="transaction not found"):
        tx._set_from_receipt(receipt)
    assert tx.status is Status.Pending


@pytest.mark.parametrize(
    "response",
    [
        {"error": {"code": -32601, "message": "debug namespace disabled"}},
        {},
        {"result": None},
        {"result": {}},
        {"result": {"failed": None}},
        {"result": {"failed": "false"}},
        {"result": {"failed": 0}},
        {"result": {"failed": 1}},
    ],
)
def test_root_only_requires_a_reliable_execution_result(receipt_case, response):
    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    request.side_effect = None
    request.return_value = response
    with pytest.raises(RPCRequestError, match="Cannot determine pre-Byzantium transaction status"):
        tx._set_from_receipt(receipt)
    assert tx.status is Status.Pending


@pytest.mark.parametrize(
    "error",
    [
        requests.exceptions.Timeout,
        requests.exceptions.ConnectionError,
        IPCTimeout,
        OSError,
        TimeoutError,
        ProviderConnectionError,
    ],
)
def test_root_only_trace_transport_failure(receipt_case, error):
    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    request.side_effect = error("unavailable")
    with pytest.raises(RPCRequestError, match="debug_traceTransaction failed"):
        tx._set_from_receipt(receipt)
    assert tx.status is Status.Pending


def test_missing_status_and_root_is_not_success(receipt_case):
    tx, receipt, request = receipt_case
    with pytest.raises(RPCRequestError, match="neither status nor a pre-Byzantium root"):
        tx._set_from_receipt(receipt)
    request.assert_not_called()
    assert tx.status is Status.Pending


@pytest.mark.parametrize("failed, expected", [(False, Status.Confirmed), (True, Status.Reverted)])
def test_constructor_accepts_root_only_receipts(receipt_case, monkeypatch, failed, expected):
    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    receipt["blockHash"] = "0x5555555555555555555555555555555555555555555555555555555555555555"
    request.side_effect = None
    request.return_value = {"result": {"failed": failed, "structLogs": []}}
    _mock_mined_transaction(monkeypatch, tx, receipt)
    result = TransactionReceipt(TXID, silent=True, required_confs=0)
    assert result.status is expected
    assert result._confirmed.is_set()
    request.assert_called_once()


def _mock_mined_transaction(monkeypatch, tx, receipt):
    from brownie.network import transaction

    transaction.web3.eth = SimpleNamespace(
        get_transaction=Mock(
            return_value={
                "from": tx.sender,
                "to": tx.receiver,
                "value": tx.value,
                "gasPrice": 21000000000,
                "gas": tx.gas_limit,
                "input": HexBytes("0x"),
                "nonce": 0,
                "blockNumber": 3500000,
            }
        ),
        get_transaction_count=Mock(return_value=1),
        get_transaction_receipt=Mock(return_value=receipt),
    )
    monkeypatch.setattr("brownie.network.transaction.state._find_contract", lambda address: None)


def test_constructor_propagates_unavailable_legacy_status(receipt_case, monkeypatch):
    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    receipt["blockHash"] = "0x5555555555555555555555555555555555555555555555555555555555555555"
    request.side_effect = None
    request.return_value = {"error": {"code": -32601, "message": "debug namespace disabled"}}
    _mock_mined_transaction(monkeypatch, tx, receipt)
    with pytest.raises(RPCRequestError, match="debug namespace disabled"):
        TransactionReceipt(TXID, silent=True, required_confs=0)


def test_nonblocking_receipt_preserves_error_for_wait(receipt_case, monkeypatch):
    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    receipt["blockHash"] = "0x5555555555555555555555555555555555555555555555555555555555555555"
    request.side_effect = None
    request.return_value = {"error": {"code": -32601, "message": "debug namespace disabled"}}
    _mock_mined_transaction(monkeypatch, tx, receipt)
    result = TransactionReceipt(TXID, silent=True, required_confs=0, is_blocking=False)
    assert result._confirmed.wait(timeout=2)
    with pytest.raises(RPCRequestError, match="debug namespace disabled"):
        result.wait(1)
    assert result.status is Status.Pending


def test_account_waiter_propagates_legacy_status_error(receipt_case, monkeypatch):
    from brownie.network import account

    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    receipt["blockHash"] = "0x5555555555555555555555555555555555555555555555555555555555555555"
    request.side_effect = None
    request.return_value = {"error": {"code": -32601, "message": "debug namespace disabled"}}
    _mock_mined_transaction(monkeypatch, tx, receipt)
    result = TransactionReceipt(TXID, silent=True, required_confs=0, is_blocking=False)
    assert result._confirmed.wait(timeout=2)
    monkeypatch.setattr(account, "history", SimpleNamespace(_add_tx=Mock()))
    sender = account._PrivateKeyAccount.__new__(account._PrivateKeyAccount)
    with pytest.raises(RPCRequestError, match="debug namespace disabled"):
        sender._await_confirmation(result, 1, None, None)


@pytest.mark.parametrize("error", [IPCTimeout, OSError, TimeoutError, ProviderConnectionError])
def test_constructor_propagates_non_http_trace_failure(receipt_case, monkeypatch, error):
    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    receipt["blockHash"] = "0x5555555555555555555555555555555555555555555555555555555555555555"
    request.side_effect = error("unavailable")
    _mock_mined_transaction(monkeypatch, tx, receipt)
    with pytest.raises(RPCRequestError, match="debug_traceTransaction failed") as caught:
        TransactionReceipt(TXID, silent=True, required_confs=0)
    assert isinstance(caught.value.__cause__, error)


def test_account_replacement_waiter_propagates_legacy_status_error(receipt_case, monkeypatch):
    import threading

    from brownie.network import account

    tx, receipt, request = receipt_case
    receipt["root"] = ROOT
    receipt["blockHash"] = "0x5555555555555555555555555555555555555555555555555555555555555555"
    request.side_effect = None
    request.return_value = {"error": {"code": -32601, "message": "debug namespace disabled"}}
    _mock_mined_transaction(monkeypatch, tx, receipt)
    replacement = TransactionReceipt(TXID, silent=True, required_confs=0, is_blocking=False)
    assert replacement._confirmed.wait(timeout=2)
    confirmed = threading.Event()
    confirmed.set()
    original = SimpleNamespace(
        _confirmed=confirmed, _receipt_exc=None, status=Status.Dropped, nonce=0
    )
    monkeypatch.setattr(
        account, "history", SimpleNamespace(_add_tx=Mock(), filter=Mock(return_value=[replacement]))
    )
    sender = account._PrivateKeyAccount.__new__(account._PrivateKeyAccount)
    with pytest.raises(RPCRequestError, match="debug namespace disabled"):
        sender._await_confirmation(original, 1, None, None)
    assert replacement.status is Status.Pending
