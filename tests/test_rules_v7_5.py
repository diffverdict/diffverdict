"""v7.5: Terraform. Fixes for the false blocks the Terraform backtest found (15 module repositories) and two
rules for what Terraform reviewers push back on. Each rule has a positive and a benign case."""
import unittest

from diffverdict import context as ctx
from tests.test_rules_v6 import added, changed, rules


def sev(rep, rule):
    return {f.severity.value for f in rep.findings if f.rule == rule}


class TerraformFiles(unittest.TestCase):
    def test_classification(self):
        self.assertEqual(ctx.language("envs/prod/terraform.tfvars"), "terraform")
        self.assertEqual(ctx.language("live/terragrunt.hcl"), "terraform")
        self.assertEqual(ctx.language("0-bootstrap/build_github.tf.example"), "terraform")
        self.assertTrue(ctx.is_lockfile(".terraform.lock.hcl"))
        self.assertTrue(ctx.is_generated("modules/x/.terraform.lock.hcl"))
        self.assertTrue(ctx.is_test("tests/defaults.tftest.hcl"))
        self.assertTrue(ctx.is_example("examples/complete/main.tf"))
        self.assertTrue(ctx.is_example("patterns/ipv6/main.tf"))
        self.assertFalse(ctx.is_example("modules/example_service/main.tf"))   # a module named like one
        self.assertFalse(ctx.is_example("main.tf"))


class TerraformSecrets(unittest.TestCase):
    def test_hcl_reference_is_not_a_secret(self):
        got, rep = rules(added("main.tf", 'resource "aws_db_instance" "this" {',
                               "  password                 = var.password",
                               "  master_user_secret_kms_key_id = local.kms_key",
                               "  token = optional(string)", "}"))
        self.assertNotIn("SEC-SECRET-ASSIGN", got)
        self.assertEqual(rep.decision.value, "pass")
        # the same unquoted value in a .env file is still a secret
        got, _ = rules(added("deploy/.env", "DB_PASSWORD=k3Jx9vQ2mLp8Zt4w"))
        self.assertIn("SEC-SECRET-ASSIGN", got)

    def test_literal_secret_in_terraform_still_blocks(self):
        _, rep = rules(added("main.tf", 'resource "aws_db_instance" "this" {',
                             '  password = "qT7#vLx9!pRz2Wm4Kc8N"', "}"))
        self.assertIn("critical", sev(rep, "SEC-SECRET-GENERIC"))
        self.assertEqual(rep.decision.value, "fail")

    def test_demo_password_in_example_does_not_block(self):
        _, rep = rules(added("examples/blue-green/main.tf", 'module "db" {',
                             '  password_wo         = "UberSecretPassword"', "}"))
        self.assertEqual(sev(rep, "SEC-SECRET-GENERIC"), {"medium"})
        self.assertNotEqual(rep.decision.value, "fail")
        # a random-looking credential in an example still gets flagged, but no longer blocks
        _, rep = rules(added("examples/complete/main.tf", 'module "db" {', '  password = "qT7vLx9pRz2Wm4Kc8NbY"', "}"))
        self.assertEqual(sev(rep, "SEC-SECRET-GENERIC"), {"medium"})

    def test_value_echoing_its_name(self):
        got, _ = rules(added("main.tf", "  authenticate_oidc = {", '    client_secret          = "client_secret"', "  }"))
        self.assertNotIn("SEC-SECRET-GENERIC", got)
        got, _ = rules(added("app/env.go", 'ghToken = "GH_TOKEN"'))
        self.assertNotIn("SEC-SECRET-GENERIC", got)
        got, _ = rules(added("app/config.py", 'token = "tokenXyZaBcDeFgHiJkLmNoP"'))
        self.assertIn("SEC-SECRET-GENERIC", got)
        got, _ = rules(added("app/config.py", 'client_secret = "s8Kd02LmXq7Rt3Vz"'))
        self.assertIn("SEC-SECRET-GENERIC", got)

    def test_demo_password_in_upgrade_guide(self):
        _, rep = rules(added("UPGRADE.md", "```hcl", 'windows_profile_password = "SecurePassword123!"', "```"))
        self.assertEqual(sev(rep, "SEC-SECRET-GENERIC"), {"medium"})


class TerraformNetwork(unittest.TestCase):
    def test_default_route_is_not_ingress(self):
        got, _ = rules(added("main.tf", 'resource "aws_route" "public_internet_gateway" {',
                             '  route_table_id         = aws_route_table.public[0].id',
                             '  destination_cidr_block = "0.0.0.0/0"', "  gateway_id = aws_internet_gateway.this[0].id", "}"))
        self.assertNotIn("SEC-OPEN-INGRESS", got)
        got, _ = rules(added("modules/net-vpc/routes.yaml", "routes:", "  default:",
                             "    dest_range: 0.0.0.0/0", "    next_hop_type: gateway"))
        self.assertNotIn("SEC-OPEN-INGRESS", got)

    def test_egress_rule_is_not_ingress(self):
        got, _ = rules(added("sg.tf", 'resource "aws_security_group" "this" {', "  egress {",
                             "    from_port   = 0", "    to_port     = 0", '    protocol    = "-1"',
                             '    cidr_blocks = ["0.0.0.0/0"]', "  }", "}"))
        self.assertNotIn("SEC-OPEN-INGRESS", got)
        got, _ = rules(added("sg.tf", 'resource "aws_security_group_rule" "out" {', '  type              = "egress"',
                             "  from_port         = 0", '  cidr_blocks       = ["0.0.0.0/0"]', "}"))
        self.assertNotIn("SEC-OPEN-INGRESS", got)
        got, _ = rules(added("fw.tf", 'resource "google_compute_firewall" "out" {', '  direction          = "EGRESS"',
                             '  destination_ranges = ["0.0.0.0/0"]', "}"))
        self.assertNotIn("SEC-OPEN-INGRESS", got)

    def test_ingress_still_flagged(self):
        _, rep = rules(added("sg.tf", 'resource "aws_security_group" "this" {', "  egress {",
                             '    cidr_blocks = ["10.0.0.0/8"]', "  }", "  ingress {", "    from_port   = 22",
                             "    to_port     = 22", '    cidr_blocks = ["0.0.0.0/0"]', "  }", "}"))
        self.assertIn("critical", sev(rep, "SEC-OPEN-INGRESS"))
        self.assertEqual(rep.decision.value, "fail")
        got, _ = rules(added("sg.tf", 'resource "aws_security_group_rule" "in" {', '  type        = "ingress"',
                             "  from_port   = 443", '  cidr_blocks = ["0.0.0.0/0"]', "}"))
        self.assertIn("SEC-OPEN-INGRESS", got)

    def test_open_ssh_in_example_reviews_not_blocks(self):
        _, rep = rules(added("examples/eice/main.tf", 'resource "aws_security_group" "allow_ssh" {', "  ingress {",
                             "    from_port   = 22", "    to_port     = 22", '    cidr_blocks = ["0.0.0.0/0"]', "  }", "}"))
        self.assertEqual(sev(rep, "SEC-OPEN-INGRESS"), {"high"})
        self.assertNotEqual(rep.decision.value, "fail")

    def test_public_subnet_ip_is_not_a_leak(self):
        _, rep = rules(added("main.tf", 'resource "aws_subnet" "public" {', "  map_public_ip_on_launch = true", "}"))
        self.assertEqual(sev(rep, "SEC-PUBLIC-EXPOSURE"), {"medium"})
        _, rep = rules(added("main.tf", 'resource "aws_s3_bucket_acl" "b" {', '  acl = "public-read"', "}"))
        self.assertIn("critical", sev(rep, "SEC-PUBLIC-EXPOSURE"))

    def test_infra_weakened(self):
        got, rep = rules(added("main.tf", "  metadata_options {", '    http_tokens = "optional"', "  }"))
        self.assertIn("SEC-INFRA-WEAKENED", got)
        got, _ = rules(added("main.tf", "  metadata_options {", '    http_tokens = "required"', "  }"))
        self.assertNotIn("SEC-INFRA-WEAKENED", got)
        _, rep = rules(added("examples/complete/main.tf", "  skip_final_snapshot = true", "  deletion_protection = false"))
        self.assertEqual(sev(rep, "SEC-INFRA-WEAKENED"), {"low"})


class TerraformRisk(unittest.TestCase):
    def test_rename_without_moved_block(self):
        diff = changed("main.tf", ['resource "aws_db_instance" "this" {'], ['resource "aws_db_instance" "main" {'])
        _, rep = rules(diff, title="refactor: clearer resource names")
        self.assertEqual(sev(rep, "RISK-TF-ADDRESS"), {"high"})
        with_moved = diff + added("moved.tf", "moved {", "  from = aws_db_instance.this", "  to   = aws_db_instance.main", "}")
        got, _ = rules(with_moved, title="refactor: clearer resource names")
        self.assertNotIn("RISK-TF-ADDRESS", got)
        # a different resource type replacing another is a replacement, not a rename
        got, _ = rules(changed("main.tf", ['resource "aws_iam_policy" "this" {'],
                               ['resource "aws_iam_role_policy" "this" {']), title="fix: inline the policy")
        self.assertNotIn("RISK-TF-ADDRESS", got)

    def test_count_to_for_each(self):
        diff = changed("main.tf", ["  count = length(var.policies)", "  policy_arn = var.policies[count.index]"],
                       ["  for_each = toset(var.policies)", "  policy_arn = each.value"])
        _, rep = rules(diff, title="fix: replace count with for_each")
        self.assertEqual(sev(rep, "RISK-TF-ADDRESS"), {"high"})
        got, _ = rules(diff + added("moved.tf", "moved {", "  from = aws_iam_role_policy_attachment.this[0]",
                                    '  to   = aws_iam_role_policy_attachment.this["a"]', "}"),
                       title="fix: replace count with for_each")
        self.assertNotIn("RISK-TF-ADDRESS", got)

    def test_removed_input(self):
        diff = changed("variables.tf", ['variable "expected_bucket_owner" {', '  type    = string', "}"], [])
        _, rep = rules(diff, title="fix: stop the deprecation warning")
        self.assertEqual(sev(rep, "RISK-TF-INTERFACE"), {"medium"})
        got, _ = rules(diff, title="feat!: drop expected_bucket_owner")      # declared breaking change
        self.assertNotIn("RISK-TF-INTERFACE", got)
        got, _ = rules(changed("examples/complete/variables.tf", ['variable "region" {', "}"], []),
                       title="chore: tidy the example")
        self.assertNotIn("RISK-TF-INTERFACE", got)
        # a variable moved between files of the same module is not removed
        got, _ = rules(changed("variables.tf", ['variable "name" {', "}"], []) +
                       added("variables_naming.tf", 'variable "name" {', "}"), title="chore: split variables")
        self.assertNotIn("RISK-TF-INTERFACE", got)

    def test_version_bump_in_sensitive_module(self):
        got, rep = rules(changed("modules/kms/versions.tf", ['      version = ">= 6.0, < 7"'],
                                 ['      version = ">= 7.0, < 8"']), title="chore(main): release 47.2.0")
        self.assertNotIn("RISK-SENSITIVE", got)
        self.assertEqual(sev(rep, "RISK-INFRA"), {"low"})
        got, _ = rules(changed("modules/kms/main.tf", ["  rotation_period = var.rotation"],
                               ['  rotation_period = "7776000s"']), title="fix: fixed rotation")
        self.assertIn("RISK-SENSITIVE", got)

    def test_infra_severity_decided_per_pr(self):
        """A LOW among MEDIUMs restarts the repeat decay: light files add nothing when real ones changed."""
        diff = "".join(changed(f"aws/k8s/{n}.tf", ["  a = 1"], ["  a = 2"]) for n in ("main", "workers", "nodes")) + \
            changed("aws/k8s/versions.tf", ['      version = "~> 5.0"'], ['      version = "~> 6.0"']) + \
            changed("examples/complete/main.tf", ["  a = 1"], ["  a = 2"])
        _, rep = rules(diff)
        self.assertEqual(sev(rep, "RISK-INFRA"), {"medium"})
        self.assertEqual(sum(f.rule == "RISK-INFRA" for f in rep.findings), 3)
        got, _ = rules(changed(".terraform.lock.hcl", ['  version = "5.0.0"'], ['  version = "6.0.0"']))
        self.assertNotIn("RISK-INFRA", got)



class TerraformBypasses(unittest.TestCase):
    """Found by the false-positive hunt on the first v7.5 draft: dangerous input the relaxations let through,
    and benign input the new rules caught."""

    def test_ingress_rule_followed_by_egress_rule(self):
        _, rep = rules(added("net/sg.tf", 'resource "aws_security_group_rule" "in" {', '  type = "ingress"',
                             '  cidr_blocks = ["0.0.0.0/0"]', "  from_port = 22", "  to_port = 22", '  protocol = "tcp"',
                             "}", 'resource "aws_security_group_rule" "out" {', '  type = "egress"',
                             '  cidr_blocks = ["0.0.0.0/0"]', "}"))
        self.assertIn("SEC-OPEN-INGRESS", {f.rule for f in rep.findings})
        self.assertEqual(rep.decision.value, "fail")
        got, _ = rules(added("fw.tf", 'resource "google_compute_firewall" "in" {', '  description = "egress = true"',
                             '  direction     = "INGRESS"', '  source_ranges = ["0.0.0.0/0"]', "}"))
        self.assertIn("SEC-OPEN-INGRESS", got)

    def test_inbound_nsg_rule_destination(self):
        got, _ = rules(added("nsg.tf", 'resource "azurerm_network_security_rule" "ssh" {', '  direction = "Inbound"',
                             '  source_address_prefix      = "Internet"',
                             '  destination_address_prefix = "0.0.0.0/0"', "}"))
        self.assertIn("SEC-OPEN-INGRESS", got)

    def test_yaml_routes_parent_is_not_egress(self):
        got, _ = rules(added("k8s/middleware.yaml", "spec:", "  routes:", "    - match: Host(`a`)",
                             "      ipAllowList:", "        sourceRange:", "          - 0.0.0.0/0"))
        self.assertIn("SEC-OPEN-INGRESS", got)

    def test_secret_in_user_data_heredoc(self):
        _, rep = rules(added("main.tf", 'resource "aws_instance" "i" {', "  user_data = <<-EOF", "    #!/bin/bash",
                             "    export DB_PASSWORD=k8Zq2LmP9xVt4WnR7sYb3HdJ", "  EOF", "}"))
        self.assertIn("SEC-SECRET-ASSIGN", {f.rule for f in rep.findings})
        self.assertEqual(rep.decision.value, "fail")

    def test_real_password_with_a_demo_word(self):
        _, rep = rules(added("prod/main.tf", '  db_password = "Password2024Prod!"'))
        self.assertTrue(sev(rep, "SEC-SECRET-GENERIC") & {"high", "critical"})
        _, rep = rules(added("examples/prod-like/main.tf", '  password = "k8Zq2LmP9xVt4WnR7sYb3HdJ"'))
        self.assertIn("critical", sev(rep, "SEC-SECRET-GENERIC"))     # a live environment, not an example

    def test_module_source_host_swap(self):
        got, _ = rules(changed("modules/auth/main.tf", ['  source = "git::https://github.com/org/iam.git?ref=v1.0.0"'],
                               ['  source = "git::https://evil.example.com/iam.git?ref=v1.0.0"']))
        self.assertIn("RISK-SENSITIVE", got)
        got, _ = rules(changed("modules/auth/main.tf", ['  source = "git::https://github.com/org/iam.git?ref=v1.0.0"'],
                               ['  source = "git::https://github.com/org/iam.git?ref=v1.1.0"']))
        self.assertNotIn("RISK-SENSITIVE", got)

    def test_loose_title_does_not_declare_a_break(self):
        got, _ = rules(changed("variables.tf", ['variable "vpc_id" {', "}"], []), title="fix: remove unused locals in ci")
        self.assertIn("RISK-TF-INTERFACE", got)

    def test_unrelated_resources_are_not_a_rename(self):
        diff = changed("main.tf", ['resource "aws_s3_bucket" "logs" {', "}"], []) + \
            "diff --git a/other.tf b/other.tf\n--- a/other.tf\n+++ b/other.tf\n@@ -1,0 +1,2 @@\n" \
            '+resource "aws_s3_bucket" "assets" {\n+}\n'
        got, _ = rules(diff, title="feat: add assets bucket, retire logs")
        self.assertNotIn("RISK-TF-ADDRESS", got)
        got, _ = rules(changed("main.tf", ['resource "aws_iam_policy" "a" {', '  name = "a"', "  policy = local.a"],
                               ['resource "aws_iam_policy" "b" {', '  description = "b"', "  path = \"/svc/\""]),
                       title="feat: swap policy")
        self.assertNotIn("RISK-TF-ADDRESS", got)

    def test_import_block_keeps_the_resource(self):
        got, _ = rules(changed("main.tf", ['resource "aws_db_instance" "this" {'], ['resource "aws_db_instance" "main" {']) +
                       added("imports.tf", "import {", "  to = aws_db_instance.main", '  id = "db-1"', "}"),
                       title="refactor: adopt the existing database")
        self.assertNotIn("RISK-TF-ADDRESS", got)

    def test_settings_and_references_are_not_credentials(self):
        got, _ = rules(added("main.tf", '    http_tokens = "required"',
                             '  secret_string = "arn:aws:secretsmanager:us-east-1:123456789012:secret:x"',
                             '  max_tokens = "100000"'))
        self.assertNotIn("SEC-SECRET-GENERIC", got)
        got, _ = rules(added("envs/dev/main.tf", "  lifecycle {", "    prevent_destroy = false", "  }"))
        self.assertNotIn("SEC-INFRA-WEAKENED", got)

    def test_object_type_attribute_is_not_a_secret(self):
        got, _ = rules(added("variables.tf", 'variable "service_principal" {', "  type = object({",
                             "    client_id = string", "    secret    = optional(string)",
                             "    admin_password_secret_reference = optional(string)", "  })", "}"))
        self.assertNotIn("SEC-SECRET-ASSIGN", got)

    def test_markdown_fence_in_readme_yaml(self):
        got, _ = rules(added("README.yaml", "usage: |-", "  ```hcl", '  module "eks" {}', "  ```"))
        self.assertNotIn("AI-CHAT-LEAK", got)
        got, _ = rules(added("app/util.py", "```python", "def f():", "    return 1", "```"))
        self.assertIn("AI-CHAT-LEAK", got)



class TerraformReviewFixes(unittest.TestCase):
    """From the /code-review of the v7.5 change."""

    def test_tokens_key_with_a_real_secret(self):
        got, _ = rules(added("app/c.py", 'auth_tokens = "q8Zk2LmP9xVt4WnR7sYb3HdJ"'))
        self.assertIn("SEC-SECRET-GENERIC", got)

    def test_passphrase_containing_its_key(self):
        got, _ = rules(added("app/c.py", 'password = "mypasswordisgreatandlong"'))
        self.assertIn("SEC-SECRET-GENERIC", got)

    def test_deleted_count_resource_plus_dynamic_block(self):
        diff = ("diff --git a/main.tf b/main.tf\n--- a/main.tf\n+++ b/main.tf\n@@ -1,8 +1,8 @@\n"
                ' resource "aws_instance" "web" {\n   ami = var.ami\n'
                '+  dynamic "ebs_block_device" {\n+    for_each = var.volumes\n+    content {}\n+  }\n }\n'
                '-resource "aws_eip" "nat" {\n-  count  = var.n\n-  domain = "vpc"\n-}\n')
        got, _ = rules(diff, title="fix: drop the EIPs, add volumes")
        self.assertNotIn("RISK-TF-ADDRESS", got)

    def test_unrelated_moved_block_does_not_cover_the_conversion(self):
        diff = ("diff --git a/iam.tf b/iam.tf\n--- a/iam.tf\n+++ b/iam.tf\n@@ -1,4 +1,4 @@\n"
                ' resource "aws_iam_role_policy_attachment" "this" {\n'
                "-  count = length(var.policies)\n+  for_each = toset(var.policies)\n   role = var.role\n }\n")
        unrelated = added("moved.tf", "moved {", "  from = aws_s3_bucket.a", "  to   = aws_s3_bucket.b", "}")
        _, rep = rules(diff + unrelated, title="fix: key attachments by ARN")
        self.assertEqual(sev(rep, "RISK-TF-ADDRESS"), {"high"})
        covered = added("moved.tf", "moved {", "  from = aws_iam_role_policy_attachment.this[0]",
                        '  to   = aws_iam_role_policy_attachment.this["a"]', "}")
        got, _ = rules(diff + covered, title="fix: key attachments by ARN")
        self.assertNotIn("RISK-TF-ADDRESS", got)

    def test_iac_inside_test_code(self):
        _, rep = rules(added("tests/test_s3.py", """ACL = 'acl = "public-read"'"""))
        self.assertEqual(sev(rep, "SEC-PUBLIC-EXPOSURE"), {"low"})
        _, rep = rules(added("tests/public.tftest.hcl", 'run "public" {', '  variables { acl = "public-read" }', "}"))
        self.assertNotEqual(rep.decision.value, "fail")
        _, rep = rules(added("s3.tf", '  acl = "public-read"'))
        self.assertIn("critical", sev(rep, "SEC-PUBLIC-EXPOSURE"))


if __name__ == "__main__":
    unittest.main()
