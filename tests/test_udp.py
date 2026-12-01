"""Synthetic offline contract tests; no Arcserve access or real credentials."""
import importlib.util
import unittest
from xml.etree import ElementTree as ET


class UdpContractTest(unittest.TestCase):
    def test_node_page_has_explicit_contract_sort_enums(self):
        self.assertIsNotNone(importlib.util.find_spec('arcserve_mcp'), 'UDP adapter is not implemented')
        from arcserve_mcp.udp import node_list_request
        root = ET.fromstring(node_list_request(10, 0))
        body = root.find('{http://schemas.xmlsoap.org/soap/envelope/}Body')
        operation = body[0]
        self.assertEqual(operation.tag, '{http://webservice.edge.arcserve.ca.com/}getNodeList')
        self.assertIsNone(operation.find('nodeFilter'))
        paging = operation.find('pagingConfig')
        self.assertEqual([(e.tag, e.text) for e in paging], [
            ('orderCol', 'hostname'), ('orderType', 'ASC'),
            ('pagesize', '10'), ('startpos', '0'),
        ])


if __name__ == '__main__':
    unittest.main()
