"""UDP SOAP contract helpers. No mutable product operations are exposed."""
from xml.etree import ElementTree as ET
from .transport import IntegrationError
from .contracts import project, warnings

SOAP_NS = 'http://schemas.xmlsoap.org/soap/envelope/'
UDP_NS = 'http://webservice.edge.arcserve.ca.com/'


def node_list_request(page_size: int = 10, offset: int = 0) -> bytes:
    """Build a bounded node page with explicit, WSDL-declared sort values."""
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError('page_size must be an integer from 1 to 100')
    if type(offset) is not int or not 0 <= offset <= 1_000_000:
        raise ValueError('offset must be an integer from 0 to 1000000')
    envelope = ET.Element(f'{{{SOAP_NS}}}Envelope')
    body = ET.SubElement(envelope, f'{{{SOAP_NS}}}Body')
    operation = ET.SubElement(body, f'{{{UDP_NS}}}getNodeList')
    paging = ET.SubElement(operation, 'pagingConfig')
    for name, value in [('orderCol', 'hostname'), ('orderType', 'ASC'),
                        ('pagesize', str(page_size)), ('startpos', str(offset))]:
        ET.SubElement(paging, name).text = value
    return ET.tostring(envelope, encoding='utf-8', xml_declaration=True)


class UdpModule:
    """Reusable UDP reader through the dedicated worker, never through Backup."""
    FIELDS = frozenset({'id', 'nodeId', 'hostname', 'vmName', 'd2dInstalled', 'hyperVMachine',
                        'VMwareMachine', 'physicalMachine', 'nodeType', 'jobRunning'})

    def __init__(self, transport):
        self.transport = transport

    def nodes_list(self, page_size=10, offset=0):
        try:
            node_list_request(page_size, offset)
        except ValueError:
            raise IntegrationError('invalid_request') from None
        result = self.transport.call('udp_nodes_list', {'page_size': page_size, 'offset': offset})
        rows = result.get('nodes')
        if type(rows) is not list or len(rows) > page_size or any(type(r) is not dict for r in rows):
            raise IntegrationError('parse_error')
        cursor = result.get('next_offset')
        if cursor is not None and (type(cursor) is not int or not offset < cursor <= 1_000_000):
            raise IntegrationError('parse_error')
        if result.get('complete') is True and cursor is not None:
            raise IntegrationError('parse_error')
        reported = result.get('reportedTotalCount')
        if reported is not None and (type(reported) not in (str, int) or
                                     not str(reported).isascii() or not str(reported).isdigit() or
                                     len(str(reported)) > 20):
            raise IntegrationError('parse_error')
        return {'nodes': [project(row, self.FIELDS) for row in rows],
                'total': None, 'reported_total_count': reported,
                'next_offset': cursor, 'complete': result.get('complete') is True,
                'warnings': warnings(result, ['page_count_is_not_global_total'])}
