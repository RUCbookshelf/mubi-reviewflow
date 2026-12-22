import unittest

from build.tests import test_216_management_routes as fixture


class PersonalCatalogRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class CatalogFixture(fixture.ManagementRoutesTests):
            account_suffix = "-catalog"

        cls.team = CatalogFixture
        cls.team.setUpClass()
        cls.client, cls.task_id = cls.team.client, cls.team.task_id

    @classmethod
    def tearDownClass(cls):
        cls.team.tearDownClass()

    def test_old_label_endpoints_are_retired(self):
        base = f'/api/tasks/{self.task_id}/personal-catalog'
        member = self.team._auth('p18membera')
        for method, path in [('POST', '/preview'), ('POST', '/commit'),
                             ('POST', '/list'), ('GET', '/receipts/old')]:
            with self.subTest(path=path):
                response = self.client.request(method, base + path, headers=member)
                self.assertEqual(response.status_code, 404, response.text)

