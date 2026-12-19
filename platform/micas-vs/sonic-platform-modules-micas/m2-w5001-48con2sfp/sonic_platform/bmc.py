#!/usr/bin/env python3
#############################################################################
#
# Implementation of the SONiC Platform Base BMC API for M2-W5001-48CON2SFP.
#
#############################################################################

try:
    import ast
    import json
    import string

    from eepromutil.fru import ipmifru
    from restful_util.restful_api import RestfulApiClient
    from sonic_platform_base.bmc_base import BMCBase
    from sonic_py_common.logger import Logger
except ImportError as error:
    raise ImportError(str(error) + "- required module not found")


logger = Logger('sonic_platform.bmc')

DEFAULT_BMC_ADDR = '240.1.1.1'
RAWCMD_URL = '/api/hw/rawcmd'
BMC_INFO_URL = '/api/bmc/info'
GET_SYSFRU_CMD = (
    '/usr/local/bin/wb_rawcmd_cli diag cmd bmc_get_e2_bin '
    '-json "{\'index\': 0, \'e2type\': u\'E2_SYSFRU\'}"'
)

_STATUS_OK_VALUES = ('ok', 'success', '0', '200')


def _is_ok_status(value):
    return str(value).strip().lower() in _STATUS_OK_VALUES


def _get_bmc_addr():
    # W5001 BMC REST is reachable at 240.1.1.1. bmc.json may carry the
    # generic smartswitch address (169.254.100.1), which is not routable here.
    return DEFAULT_BMC_ADDR


def _unwrap_outputs(payload):
    """Unwrap the rawcmd Outputs list from a REST response."""
    if payload is None or isinstance(payload, (str, list, tuple)):
        return payload
    if not isinstance(payload, dict):
        return None

    status = payload.get('status', payload.get('message'))
    if status is not None and not _is_ok_status(status):
        return None

    data = payload.get('data')
    if isinstance(data, dict):
        for key in ('Outputs', 'outputs', 'result'):
            if key in data:
                return data[key]

    for key in ('Outputs', 'outputs', 'result', 'ret_info', 'data'):
        if payload.get(key) is not None:
            return payload[key]
    return None


def _parse_rawcmd_result(payload):
    """Return the ret_info member produced by bmc_get_e2_bin."""
    outputs = _unwrap_outputs(payload)
    if outputs is None:
        return None

    if isinstance(outputs, (list, tuple)):
        if not outputs:
            return None
        result = outputs[0]
    else:
        result = outputs

    if isinstance(result, dict):
        status = result.get('status')
        if status is not None and not _is_ok_status(status):
            return None
        return result.get('ret_info', result.get('data', result))

    if not isinstance(result, str):
        return result

    text = result.strip()
    if not text:
        return None

    parsed = None
    for parser in (ast.literal_eval, json.loads):
        try:
            parsed = parser(text)
            break
        except (ValueError, SyntaxError, TypeError):
            continue

    if parsed is None:
        return text
    if isinstance(parsed, dict):
        status = parsed.get('status')
        if status is not None and not _is_ok_status(status):
            return None
        return parsed.get('ret_info', parsed.get('data', parsed))
    return parsed


def _to_byte_string(value):
    """
    Convert the binary returned by bmc_get_e2_bin into a byte-per-character
    string, matching the decode mode used by the ac51-48c2g pltfm.py e2 show:
    a list like ['0x01', '0x02', ...] is converted with chr(int(item, 16)).
    """
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode('latin-1')

    if isinstance(value, (list, tuple)):
        if not value:
            return None
        first = value[0]
        if isinstance(first, str) and first[:2].lower() == '0x':
            try:
                return ''.join(chr(int(item, 16)) for item in value)
            except (TypeError, ValueError):
                return None
        if isinstance(first, int):
            return ''.join(chr(item & 0xff) for item in value)
        try:
            return ''.join(chr(int(item, 16)) for item in value)
        except (TypeError, ValueError):
            return None

    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text[:2].lower() == '0x':
            items = [item.strip() for item in text.split(',') if item.strip()]
            if len(items) > 1:
                try:
                    return ''.join(chr(int(item, 16)) for item in items)
                except ValueError:
                    return None
            text = text[2:].strip()
        if text and all(char in string.hexdigits for char in text) and len(text) % 2 == 0:
            return bytes.fromhex(text).decode('latin-1')
        return value
    return None


def _clean(value):
    if value is None:
        return ''
    if isinstance(value, bytes):
        value = value.decode('latin-1')
    return str(value).strip()


class Bmc(BMCBase):
    """BMC device backed by the Micas BMC REST API."""

    def __init__(self, addr=None):
        BMCBase.__init__(self, addr or _get_bmc_addr())
        self._client = RestfulApiClient()
        self._client.BmcBaseUrl = 'http://%s:8080' % self.addr

    def get_presence(self):
        return True

    def _decode_eeprom(self, eeprom_bin):
        fru = ipmifru()
        fru.decodeBin(eeprom_bin)

        board = {}
        product = {}
        if fru.boardInfoArea is not None:
            board = fru.boardInfoArea.todict()
        if fru.productInfoArea is not None:
            try:
                product = fru.productInfoArea.todict()
            except (TypeError, ValueError):
                product = {}

        def first(*values):
            for value in values:
                cleaned = _clean(value)
                if cleaned:
                    return cleaned
            return 'N/A'

        return {
            'Manufacturer': first(product.get('productManufacturer'),
                                  board.get('boardManufacturer')),
            'Model': first(product.get('productName'),
                           board.get('boardProductName')),
            'PartNumber': first(product.get('productPartModelName'),
                                board.get('boardPartNumber')),
            'SerialNumber': first(product.get('productSerialNumber'),
                                  board.get('boardSerialNumber')),
        }

    def get_eeprom(self):
        try:
            payload = self._client.post_request(RAWCMD_URL, {'Command': GET_SYSFRU_CMD})
            if payload is None:
                logger.log_error('Failed to get BMC EEPROM info: rawcmd request failed')
                return {}
            ret_info = _parse_rawcmd_result(payload)
            eeprom_bin = _to_byte_string(ret_info)
            if not eeprom_bin:
                logger.log_error('Failed to get BMC EEPROM info: invalid ret_info')
                return {}
            eeprom_info = self._decode_eeprom(eeprom_bin)
            try:
                eeprom_info['PowerState'] = 'On' if self.get_status() else 'Off'
            except Exception as error:
                logger.log_error('Failed to get BMC power state: %s' % str(error))
                eeprom_info['PowerState'] = 'N/A'
            return eeprom_info
        except Exception as error:
            logger.log_error('Failed to get BMC EEPROM info: %s' % str(error))
            return {}

    def get_version(self):
        try:
            payload = self._client.get_request(BMC_INFO_URL)
            if isinstance(payload, dict):
                status = payload.get('status', payload.get('message'))
                if status is None or _is_ok_status(status):
                    data = payload.get('data', payload)
                    if isinstance(data, dict):
                        for key in ('Version', 'version', 'FirmwareVersion'):
                            version = _clean(data.get(key))
                            if version:
                                return version
            return 'N/A'
        except Exception as error:
            logger.log_error('Failed to get BMC firmware version: %s' % str(error))
            return 'N/A'
