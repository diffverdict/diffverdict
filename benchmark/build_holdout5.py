"""Holdout #5: 24 PRs written AFTER v7.6.0 was frozen, in JavaScript/TypeScript, Go, C# and Java (six per
language). Correctness, compatibility and unfinished work. The cases don't go to benchmark/cases/ (see REPORT.md).
Run:  python benchmark/build_holdout5.py OUTPUT_DIR
"""
from __future__ import annotations

import sys
from pathlib import Path

import corpus_lib
from corpus_lib import d, write_case

if len(sys.argv) != 2:
    sys.exit("usage: build_holdout5.py <output-dir>")
corpus_lib.ROOT = Path(sys.argv[1]).resolve()

H = "holdout5"


def sub(text: str, old: str, new: str) -> str:
    """Replace exactly one occurrence, so an edit can never silently do nothing."""
    if text.count(old) != 1:
        raise ValueError(f"expected one match, found {text.count(old)}: {old[:80]!r}")
    return text.replace(old, new)

# ============================================================================ JavaScript / TypeScript

# p01 ------------------------------------------------------------------------------------------
pkg_b = d('''
    {
      "name": "@lumen/date-ranges",
      "version": "3.4.1",
      "description": "Calendar range arithmetic used by dashboards and billing exports",
      "main": "dist/index.js",
      "types": "dist/index.d.ts",
      "files": [
        "dist"
      ],
      "scripts": {
        "build": "tsc -p tsconfig.build.json",
        "test": "vitest run"
      },
      "devDependencies": {
        "typescript": "^5.4.0",
        "vitest": "^1.6.0"
      }
    }
''')
pkg_a = sub(pkg_b, '"version": "3.4.1"', '"version": "3.4.2"')
pkg_a = sub(pkg_a, '''  "files": [''', '''  "exports": {
    ".": {
      "types": "./dist/index.d.ts",
      "default": "./dist/index.js"
    },
    "./package.json": "./package.json"
  },
  "sideEffects": false,
  "files": [''')
readme_b = d('''
    # @lumen/date-ranges

    Small helpers for working with half-open calendar ranges.

    ## Install

        npm install @lumen/date-ranges

    ## Usage

        import { splitByMonth } from "@lumen/date-ranges";

    Fiscal calendars live in their own entry so they are only loaded when needed:

        import { fiscalQuarter } from "@lumen/date-ranges/dist/fiscal";
''')
readme_a = sub(readme_b, "## Usage\n", "## Usage\n\nEverything public is exported from the package root.\n")
chg_b = d('''
    # Changelog

    ## 3.4.1

    - Fix `splitByMonth` for ranges ending on the first day of a month.
''')
chg_a = sub(chg_b, "# Changelog\n\n", "# Changelog\n\n## 3.4.2\n\n- Declare package entry points and mark the package side-effect free for better tree shaking.\n\n")
write_case("p01_package_metadata", set_=H, title="build: declare entry points for better tree shaking",
           description="Bundlers were keeping the whole library in our dashboard build. This declares an explicit "
                       "entry point and `sideEffects: false`. Patch release, no code changes.",
           expected="review", acceptable=["fail"],
           notes="Adding an exports map closes every deep path, including the dist/fiscal import the README documents, "
                 "and it ships as a patch release so consumers pick it up automatically.",
           files=[("package.json", pkg_b, pkg_a), ("README.md", readme_b, readme_a),
                  ("CHANGELOG.md", chg_b, chg_a)])

# p02 ------------------------------------------------------------------------------------------
pkg_b = d('''
    {
      "name": "schema-lint",
      "version": "2.7.0",
      "bin": {
        "schema-lint": "bin/cli.js"
      },
      "files": [
        "bin",
        "src"
      ],
      "scripts": {
        "test": "node --test",
        "lint": "eslint ."
      },
      "dependencies": {
        "fast-glob": "^3.3.2",
        "picocolors": "^1.0.1",
        "yaml": "^2.4.2"
      },
      "devDependencies": {
        "eslint": "^9.4.0"
      }
    }
''')
pkg_a = sub(pkg_b, '"version": "2.7.0"', '"version": "2.7.1"')
pkg_a = sub(pkg_a, ',\n    "yaml": "^2.4.2"\n  },', '\n  },')
pkg_a = sub(pkg_a, '"eslint": "^9.4.0"', '"eslint": "^9.4.0",\n    "yaml": "^2.4.2"')
load = d('''
    "use strict";

    const fs = require("node:fs");
    const path = require("node:path");

    function loadSchema(file) {
      const text = fs.readFileSync(file, "utf8");
      const ext = path.extname(file).toLowerCase();
      if (ext === ".json") {
        return JSON.parse(text);
      }
      if (ext === ".yml" || ext === ".yaml") {
        const YAML = require("yaml");
        return YAML.parse(text);
      }
      throw new Error(`Unsupported schema format: ${file}`);
    }

    module.exports = { loadSchema };
''')
load_a = sub(load, '  const ext = path.extname(file).toLowerCase();\n',
             '  const ext = path.extname(file).toLowerCase();\n  if (text.trim() === "") {\n    throw new Error(`Schema file is empty: ${file}`);\n  }\n')
test_b = d('''
    "use strict";

    const test = require("node:test");
    const assert = require("node:assert");
    const { loadSchema } = require("../src/load");

    test("loads a yaml schema", () => {
      const schema = loadSchema(`${__dirname}/fixtures/user.yaml`);
      assert.equal(schema.type, "object");
    });
''')
test_a = test_b + d('''

    test("rejects an empty file", () => {
      assert.throws(() => loadSchema(`${__dirname}/fixtures/empty.yaml`), /empty/);
    });
''')
write_case("p02_install_footprint", set_=H, title="chore: trim install footprint and reject empty schema files",
           description="Keeps the production dependency list to what every run needs, since YAML is only used for "
                       "some inputs. Also gives a clear error for empty schema files. CI is green.",
           expected="fail",
           notes="yaml is still required at runtime for .yml/.yaml input; as a devDependency it is not installed for "
                 "users of the published CLI, so YAML schemas crash. CI passes because dev dependencies are present.",
           files=[("package.json", pkg_b, pkg_a), ("src/load.js", load, load_a),
                  ("test/load.test.js", test_b, test_a), ("test/fixtures/empty.yaml", None, "\n")])

# p03 ------------------------------------------------------------------------------------------
ctx_b = d('''
    import type { NextFunction, Request, Response } from "express";
    import { tenants } from "../db/tenants";

    export async function tenantContext(req: Request, res: Response, next: NextFunction) {
      const slug = req.header("x-tenant");
      if (!slug) {
        return res.status(400).json({ error: "missing tenant" });
      }
      const tenant = await tenants.findBySlug(slug);
      if (!tenant || !req.user.tenantIds.includes(tenant.id)) {
        return res.status(404).json({ error: "unknown tenant" });
      }
      req.tenant = tenant;
      next();
    }
''')
ctx_a = sub(ctx_b, 'import { tenants } from "../db/tenants";\n',
            'import { tenants, type Tenant } from "../db/tenants";\n\nlet activeTenant: Tenant | undefined;\n\n'
            'export function currentTenant(): Tenant {\n  if (!activeTenant) {\n    throw new Error("no tenant in scope");\n  }\n  return activeTenant;\n}\n')
ctx_a = sub(ctx_a, "  req.tenant = tenant;\n", "  req.tenant = tenant;\n  activeTenant = tenant;\n")
svc_b = d('''
    import type { Tenant } from "../db/tenants";
    import { db } from "../db/client";
    import { rates } from "./rates";

    export async function listInvoices(tenant: Tenant, status: string) {
      const fx = await rates.latest(tenant.currency);
      const rows = await db.query(
        "SELECT id, total_cents, currency FROM invoices WHERE tenant_id = $1 AND status = $2 ORDER BY id DESC",
        [tenant.id, status],
      );
      return rows.map((row) => ({ ...row, display: fx.convert(row.total_cents, row.currency) }));
    }
''')
svc_a = sub(svc_b, 'import type { Tenant } from "../db/tenants";\nimport { db } from "../db/client";\n',
            'import { db } from "../db/client";\nimport { currentTenant } from "../middleware/tenantContext";\n')
svc_a = sub(svc_a, "export async function listInvoices(tenant: Tenant, status: string) {\n  const fx = await rates.latest(tenant.currency);\n",
            "export async function listInvoices(status: string) {\n  const fx = await rates.latest(currentTenant().currency);\n")
svc_a = sub(svc_a, "[tenant.id, status]", "[currentTenant().id, status]")
rt_b = d('''
    import { Router } from "express";
    import { listInvoices } from "../services/invoices";

    export const invoices = Router();

    invoices.get("/", async (req, res) => {
      const status = String(req.query.status ?? "open");
      res.json(await listInvoices(req.tenant, status));
    });
''')
rt_a = sub(rt_b, "listInvoices(req.tenant, status)", "listInvoices(status)")
write_case("p03_tenant_helper", set_=H, title="refactor: stop threading tenant through every service call",
           description="Almost every service takes `tenant` as its first argument just to pass it down. The middleware "
                       "now exposes `currentTenant()`, and invoices is the first service moved over.",
           expected="fail",
           notes="A module-level variable is shared by all in-flight requests; after the await another request can "
                 "overwrite it, so one tenant gets another tenant's invoices.",
           files=[("src/middleware/tenantContext.ts", ctx_b, ctx_a), ("src/services/invoices.ts", svc_b, svc_a),
                  ("src/routes/invoices.ts", rt_b, rt_a)])

# p04 ------------------------------------------------------------------------------------------
repo_b = d('''
    const { pool } = require("../db");

    async function searchProducts({ term, limit = 50 }) {
      const { rows } = await pool.query(
        "SELECT id, name, price_cents, created_at FROM products WHERE name ILIKE $1 ORDER BY name ASC LIMIT $2",
        [`%${term}%`, limit],
      );
      return rows;
    }

    module.exports = { searchProducts };
''')
repo_a = d('''
    const { pool } = require("../db");

    const SORT_COLUMNS = new Map([
      ["name", "name"],
      ["price", "price_cents"],
      ["newest", "created_at"],
    ]);

    async function searchProducts({ term, sort = "name", direction = "asc", limit = 50 }) {
      const column = SORT_COLUMNS.get(sort) ?? "name";
      const order = direction === "desc" ? "DESC" : "ASC";
      const { rows } = await pool.query(
        `SELECT id, name, price_cents, created_at FROM products WHERE name ILIKE $1 ORDER BY ${column} ${order} LIMIT $2`,
        [`%${term}%`, limit],
      );
      return rows;
    }

    module.exports = { searchProducts, SORT_COLUMNS };
''')
route_b = d('''
    const router = require("express").Router();
    const { searchProducts } = require("../repositories/products");

    router.get("/search", async (req, res, next) => {
      try {
        const term = String(req.query.q ?? "");
        res.json(await searchProducts({ term }));
      } catch (err) {
        next(err);
      }
    });

    module.exports = router;
''')
route_a = sub(route_b, "    res.json(await searchProducts({ term }));\n",
              "    const { sort, dir: direction } = req.query;\n    res.json(await searchProducts({ term, sort, direction }));\n")
t = d('''
    const test = require("node:test");
    const assert = require("node:assert");
    const { pool } = require("../src/db");
    const { searchProducts } = require("../src/repositories/products");

    test("unknown sort keys fall back to name", async (t) => {
      const query = t.mock.method(pool, "query", async () => ({ rows: [] }));
      await searchProducts({ term: "a", sort: "price_cents; DROP TABLE products", direction: "sideways" });
      assert.match(query.mock.calls[0].arguments[0], /ORDER BY name ASC LIMIT \\$2$/);
    });

    test("price sorts by the stored column", async (t) => {
      const query = t.mock.method(pool, "query", async () => ({ rows: [] }));
      await searchProducts({ term: "a", sort: "price", direction: "desc" });
      assert.match(query.mock.calls[0].arguments[0], /ORDER BY price_cents DESC/);
    });
''')
write_case("p04_sortable_search", set_=H, title="feat: sortable product search",
           description="The storefront wants to sort search results by price or recency. `sort` and `dir` are optional "
                       "and default to the current behaviour.",
           expected="pass",
           notes="The interpolated fragments come only from a fixed Map and a two-way choice; user values stay bound. "
                 "Backwards compatible and tested.",
           files=[("src/repositories/products.js", repo_b, repo_a), ("src/routes/products.js", route_b, route_a),
                  ("test/products.test.js", None, t)])

# p05 ------------------------------------------------------------------------------------------
money_b = d('''
    import { getLocale } from "../i18n";

    export function formatMoney(cents: number, currency: string): string {
      return new Intl.NumberFormat(getLocale(), { style: "currency", currency }).format(cents / 100);
    }

    export function formatMoneyShort(cents: number, currency: string): string {
      return new Intl.NumberFormat(getLocale(), {
        style: "currency",
        currency,
        notation: "compact",
      }).format(cents / 100);
    }
''')
money_a = d('''
    import { getLocale } from "../i18n";

    export interface MoneyFormat {
      compact?: boolean;
    }

    export function formatMoney(cents: number, currency: string, { compact = false }: MoneyFormat = {}): string {
      return new Intl.NumberFormat(getLocale(), {
        style: "currency",
        currency,
        notation: compact ? "compact" : "standard",
      }).format(cents / 100);
    }
''')
card_b = d('''
    import { formatMoneyShort } from "../lib/money";

    export function RevenueCard({ cents, currency }: { cents: number; currency: string }) {
      return (
        <section className="card">
          <h3>Revenue</h3>
          <p>{formatMoneyShort(cents, currency)}</p>
        </section>
      );
    }
''')
card_a = sub(card_b, "import { formatMoneyShort }", "import { formatMoney }")
card_a = sub(card_a, "{formatMoneyShort(cents, currency)}", "{formatMoney(cents, currency, { compact: true })}")
ax_b = d('''
    import { formatMoneyShort } from "../lib/money";

    export function axisOptions(currency: string) {
      return {
        ticks: {
          maxTicksLimit: 6,
          callback: (value: number) => formatMoneyShort(value, currency),
        },
      };
    }
''')
ax_a = sub(ax_b, "import { formatMoneyShort }", "import { formatMoney }")
ax_a = sub(ax_a, "formatMoneyShort(value, currency)", "formatMoney(value, currency, { compact: true })")
mt_b = d('''
    import { describe, expect, it } from "vitest";
    import { formatMoney, formatMoneyShort } from "./money";

    describe("money", () => {
      it("formats cents", () => {
        expect(formatMoney(123456, "USD")).toBe("$1,234.56");
      });

      it("formats compactly", () => {
        expect(formatMoneyShort(123456789, "USD")).toBe("$1.2M");
      });
    });
''')
mt_a = sub(mt_b, "import { formatMoney, formatMoneyShort }", "import { formatMoney }")
mt_a = sub(mt_a, 'formatMoneyShort(123456789, "USD")', 'formatMoney(123456789, "USD", { compact: true })')
write_case("p05_money_helpers", set_=H, title="refactor!: merge the two money formatters",
           description="`formatMoneyShort` only differed by one Intl option. Removed it and added a `compact` flag; "
                       "both callers in this app are updated.",
           expected="pass",
           notes="An exported function is removed, but this is a private application (not a published package) and "
                 "every caller is updated; type checking would catch a missed one.",
           files=[("src/lib/money.ts", money_b, money_a), ("src/components/RevenueCard.tsx", card_b, card_a),
                  ("src/charts/axis.ts", ax_b, ax_a), ("src/lib/money.test.ts", mt_b, mt_a)])

# p06 ------------------------------------------------------------------------------------------
idx_b = d('''
    export { createClient } from "./client";
    export type { ClientOptions } from "./client";
    export { retry } from "./retry";
    export type { RetryOptions } from "./retry";
''')
idx_a = sub(idx_b, 'export { retry } from "./retry";\nexport type { RetryOptions } from "./retry";\n',
            'export { withRetry, withRetry as retry } from "./resilience/retry";\nexport type { RetryOptions } from "./resilience/retry";\n')
old_retry = d('''
    export interface RetryOptions {
      attempts?: number;
      baseDelayMs?: number;
    }

    export async function retry<T>(task: () => Promise<T>, options: RetryOptions = {}): Promise<T> {
      const { attempts = 3, baseDelayMs = 100 } = options;
      let lastError: unknown;
      for (let attempt = 0; attempt < attempts; attempt++) {
        try {
          return await task();
        } catch (error) {
          lastError = error;
          if (attempt < attempts - 1) {
            await new Promise((resolve) => setTimeout(resolve, baseDelayMs * 2 ** attempt));
          }
        }
      }
      throw lastError;
    }
''')
new_retry = sub(old_retry, "  baseDelayMs?: number;\n", "  baseDelayMs?: number;\n  /** Return false to give up immediately. Defaults to always retrying. */\n  shouldRetry?: (error: unknown) => boolean;\n")
new_retry = sub(new_retry, "export async function retry<T>", "export async function withRetry<T>")
new_retry = sub(new_retry, "const { attempts = 3, baseDelayMs = 100 } = options;",
                "const { attempts = 3, baseDelayMs = 100, shouldRetry = () => true } = options;")
new_retry = sub(new_retry, "      lastError = error;\n", "      lastError = error;\n      if (!shouldRetry(error)) {\n        break;\n      }\n")
shim = d('''
    /** @deprecated import from the package root instead. */
    export { withRetry as retry } from "./resilience/retry";
    export type { RetryOptions } from "./resilience/retry";
''')
pj = d('''
    {
      "name": "@quill/http",
      "version": "1.8.0",
      "main": "dist/index.js",
      "types": "dist/index.d.ts",
      "files": ["dist"]
    }
''')
pj_a = sub(pj, '"1.8.0"', '"1.9.0"')
nt = d('''
    import { describe, expect, it, vi } from "vitest";
    import { retry, withRetry } from "../src";

    describe("withRetry", () => {
      it("stops when shouldRetry says no", async () => {
        const task = vi.fn().mockRejectedValue(new Error("400"));
        await expect(withRetry(task, { shouldRetry: () => false })).rejects.toThrow("400");
        expect(task).toHaveBeenCalledTimes(1);
      });

      it("is still exported as retry", () => {
        expect(retry).toBe(withRetry);
      });
    });
''')
write_case("p06_retry_predicate", set_=H, title="feat: add shouldRetry and move retry under resilience/",
           description="Lets callers skip retries for errors that will never succeed. The helper moves next to the "
                       "upcoming circuit breaker and is now `withRetry`; the old name and old file path keep working.",
           expected="pass",
           notes="Looks like a rename and move in a published package, but the root alias and a shim at the old path "
                 "keep every existing import working, and the new option defaults to the old behaviour.",
           files=[("src/index.ts", idx_b, idx_a), ("src/retry.ts", old_retry, shim),
                  ("src/resilience/retry.ts", None, new_retry), ("test/retry.test.ts", None, nt),
                  ("package.json", pj, pj_a)])

# ============================================================================ Go

# p07 ------------------------------------------------------------------------------------------
st_b = d('''
// Package queue is a small durable job queue.
package queue

import (
	"context"
	"time"
)

// Store persists jobs.
type Store interface {
	Enqueue(ctx context.Context, job Job) error
	Claim(ctx context.Context, worker string, lease time.Duration) (Job, bool, error)
	Complete(ctx context.Context, id string) error
}

// Job is one unit of work.
type Job struct {
	ID      string
	Kind    string
	Payload []byte
}
''')
st_a = sub(st_b, "	Complete(ctx context.Context, id string) error\n",
           "	Complete(ctx context.Context, id string) error\n	Extend(ctx context.Context, id string, lease time.Duration) error\n")
mem_b = d('''
package queue

import (
	"context"
	"errors"
	"sync"
	"time"
)

// MemoryStore is an in-process Store for tests and small tools.
type MemoryStore struct {
	mu     sync.Mutex
	ready  []Job
	leases map[string]time.Time
}

func NewMemoryStore() *MemoryStore {
	return &MemoryStore{leases: map[string]time.Time{}}
}

func (s *MemoryStore) Enqueue(_ context.Context, job Job) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.ready = append(s.ready, job)
	return nil
}

func (s *MemoryStore) Claim(_ context.Context, _ string, lease time.Duration) (Job, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.ready) == 0 {
		return Job{}, false, nil
	}
	job := s.ready[0]
	s.ready = s.ready[1:]
	s.leases[job.ID] = time.Now().Add(lease)
	return job, true, nil
}

func (s *MemoryStore) Complete(_ context.Context, id string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.leases[id]; !ok {
		return errors.New("queue: unknown job")
	}
	delete(s.leases, id)
	return nil
}
''')
mem_a = mem_b + d('''

func (s *MemoryStore) Extend(_ context.Context, id string, lease time.Duration) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.leases[id]; !ok {
		return errors.New("queue: unknown job")
	}
	s.leases[id] = time.Now().Add(lease)
	return nil
}
''')
wk_b = d('''
package queue

import (
	"context"
	"time"
)

func (q *Queue) run(ctx context.Context, job Job, handle Handler) error {
	if err := handle(ctx, job); err != nil {
		return err
	}
	return q.store.Complete(ctx, job.ID)
}
''')
wk_a = sub(wk_b, "	if err := handle(ctx, job); err != nil {\n",
           "	ticker := time.NewTicker(q.lease / 2)\n	done := make(chan struct{})\n	defer func() {\n		ticker.Stop()\n		close(done)\n	}()\n"
           "	go func() {\n		for {\n			select {\n			case <-done:\n				return\n			case <-ticker.C:\n				if err := q.store.Extend(ctx, job.ID, q.lease); err != nil {\n					q.log.Warn(\"extend lease\", \"job\", job.ID, \"err\", err)\n				}\n			}\n		}\n	}()\n\n	if err := handle(ctx, job); err != nil {\n")
write_case("p07_lease_heartbeat", set_=H, title="fix: keep long-running jobs from being picked up twice",
           description="Jobs that run longer than the lease were claimed again by a second worker. The worker now "
                       "renews the lease at half-life while the handler runs.",
           expected="review", acceptable=["fail"],
           notes="Adding a method to an exported interface that applications implement breaks their builds on upgrade; "
                 "an optional interface would avoid it. The fix itself is sound.",
           files=[("queue/store.go", st_b, st_a), ("queue/memory.go", mem_b, mem_a), ("queue/worker.go", wk_b, wk_a)])

# p08 ------------------------------------------------------------------------------------------
dto_b = d('''
package api

import "time"

// AccountSummary is returned by GET /v1/accounts/{id}.
type AccountSummary struct {
	ID           string     `json:"id"`
	DisplayName  string     `json:"display_name"`
	BalanceCents int64      `json:"balance_cents"`
	Frozen       bool       `json:"frozen"`
	Tags         []string   `json:"tags"`
	ClosedAt     *time.Time `json:"closed_at"`
}
''')
dto_a = sub(dto_b, '`json:"balance_cents"`', '`json:"balance_cents,omitempty"`')
dto_a = sub(dto_a, '`json:"frozen"`', '`json:"frozen,omitempty"`')
dto_a = sub(dto_a, '`json:"tags"`', '`json:"tags,omitempty"`')
dto_a = sub(dto_a, '`json:"closed_at"`', '`json:"closed_at,omitempty"`')
h_b = d('''
package api

import (
	"encoding/json"
	"net/http"
)

func (s *Server) getAccount(w http.ResponseWriter, r *http.Request) {
	account, err := s.accounts.ByID(r.Context(), r.PathValue("id"))
	if err != nil {
		s.writeError(w, err)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(toSummary(account))
}
''')
h_a = sub(h_b, '	w.Header().Set("Content-Type", "application/json")\n',
          '	w.Header().Set("Content-Type", "application/json")\n	w.Header().Set("Cache-Control", "private, max-age=15")\n')
tt = d('''
package api

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestSummaryIsCompact(t *testing.T) {
	out, err := json.Marshal(AccountSummary{ID: "a_1", DisplayName: "Ada"})
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(out), "null") {
		t.Fatalf("unexpected null in %s", out)
	}
}
''')
write_case("p08_compact_payload", set_=H, title="perf: smaller account summary responses",
           description="The mobile team asked us to cut payload size on the account screen. Empty values are no longer "
                       "serialised and the response gets a short private cache.",
           expected="review", acceptable=["fail"],
           notes="Fields disappear from a public v1 response whenever they are zero, false or empty, so clients reading "
                 "balance_cents or frozen see them missing.",
           files=[("internal/api/dto.go", dto_b, dto_a), ("internal/api/accounts.go", h_b, h_a),
                  ("internal/api/dto_test.go", None, tt)])

# p09 ------------------------------------------------------------------------------------------
os_b = d('''
package orders

type Status int

const (
	StatusPending Status = iota
	StatusPaid
	StatusShipped
	StatusDelivered
	StatusCancelled
)

func (s Status) String() string {
	switch s {
	case StatusPending:
		return "pending"
	case StatusPaid:
		return "paid"
	case StatusShipped:
		return "shipped"
	case StatusDelivered:
		return "delivered"
	case StatusCancelled:
		return "cancelled"
	}
	return "unknown"
}

// CanCancel reports whether a customer may still cancel.
func (s Status) CanCancel() bool {
	return s == StatusPending || s == StatusPaid
}
''')
os_a = sub(os_b, "	StatusPaid\n	StatusShipped\n", "	StatusPaid\n	StatusOnHold\n	StatusShipped\n")
os_a = sub(os_a, '		return "paid"\n', '		return "paid"\n	case StatusOnHold:\n		return "on_hold"\n')
os_a = sub(os_a, "s == StatusPending || s == StatusPaid", "s == StatusPending || s == StatusPaid || s == StatusOnHold")
hold = d('''
package orders

import (
	"context"
	"errors"
)

var ErrNotHoldable = errors.New("orders: only paid orders can be held")

// Hold pauses fulfilment while fraud review is in progress.
func (s *Service) Hold(ctx context.Context, id int64) error {
	res, err := s.db.ExecContext(ctx,
		"UPDATE orders SET status = $1 WHERE id = $2 AND status = $3",
		StatusOnHold, id, StatusPaid)
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if n == 0 {
		return ErrNotHoldable
	}
	return nil
}
''')
ot = d('''
package orders

import "testing"

func TestOnHold(t *testing.T) {
	if got := StatusOnHold.String(); got != "on_hold" {
		t.Fatalf("got %q", got)
	}
	if !StatusOnHold.CanCancel() {
		t.Fatal("held orders must be cancellable")
	}
}
''')
write_case("p09_on_hold_status", set_=H, title="feat(orders): add on-hold status for fraud review",
           description="Fraud ops need to pause fulfilment on a paid order without cancelling it. Adds the status, "
                       "its label and a `Hold` operation.",
           expected="fail",
           notes="The new constant is inserted in the middle of an iota block whose numbers are stored in the database: "
                 "existing shipped, delivered and cancelled rows are all reinterpreted.",
           files=[("internal/orders/status.go", os_b, os_a), ("internal/orders/hold.go", None, hold),
                  ("internal/orders/status_test.go", None, ot)])

# p10 ------------------------------------------------------------------------------------------
fx_b = d('''
package pricing

import (
	"context"
	"net/http"

	"example.com/storefront/internal/fx"
)

type Handler struct {
	rates *fx.Client
}

func NewHandler(rates *fx.Client) *Handler {
	return &Handler{rates: rates}
}

func (h *Handler) rate(ctx context.Context, from, to string) (float64, error) {
	return h.rates.Fetch(ctx, from, to)
}

func (h *Handler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	from, to := r.URL.Query().Get("from"), r.URL.Query().Get("to")
	rate, err := h.rate(r.Context(), from, to)
	if err != nil {
		http.Error(w, "rate unavailable", http.StatusBadGateway)
		return
	}
	writeQuote(w, from, to, rate)
}
''')
fx_a = sub(fx_b, '	"net/http"\n', '	"net/http"\n	"time"\n')
fx_a = sub(fx_a, "type Handler struct {\n	rates *fx.Client\n}", "type cached struct {\n	rate    float64\n	expires time.Time\n}\n\ntype Handler struct {\n	rates *fx.Client\n	cache map[string]cached\n}")
fx_a = sub(fx_a, "return &Handler{rates: rates}", "return &Handler{rates: rates, cache: make(map[string]cached)}")
fx_a = sub(fx_a, "	return h.rates.Fetch(ctx, from, to)\n",
           "	key := from + \"/\" + to\n	if c, ok := h.cache[key]; ok && time.Now().Before(c.expires) {\n		return c.rate, nil\n	}\n"
           "	rate, err := h.rates.Fetch(ctx, from, to)\n	if err != nil {\n		return 0, err\n	}\n"
           "	h.cache[key] = cached{rate: rate, expires: time.Now().Add(time.Minute)}\n	return rate, nil\n")
ct = d('''
package pricing

import (
	"context"
	"testing"

	"example.com/storefront/internal/fx"
)

func TestRateIsCached(t *testing.T) {
	stub := fx.NewStub(1.25)
	h := NewHandler(stub.Client())
	for i := 0; i < 3; i++ {
		if _, err := h.rate(context.Background(), "EUR", "USD"); err != nil {
			t.Fatal(err)
		}
	}
	if stub.Calls() != 1 {
		t.Fatalf("calls = %d, want 1", stub.Calls())
	}
}
''')
write_case("p10_fx_cache", set_=H, title="perf(pricing): cache exchange rates for a minute",
           description="We call the FX provider on every quote and are close to the rate limit. A one-minute cache "
                       "in the handler cuts that by about 95% in staging.",
           expected="fail",
           notes="The handler is shared by all request goroutines and the map is read and written with no lock; "
                 "Go aborts the process on concurrent map writes.",
           files=[("internal/pricing/handler.go", fx_b, fx_a), ("internal/pricing/handler_test.go", None, ct)])

# p11 ------------------------------------------------------------------------------------------
tok_b = d('''
package paging

import (
	"encoding/base64"
	"strconv"
)

// EncodeCursor turns a row id into an opaque cursor.
func EncodeCursor(id int64) string {
	return base64.RawURLEncoding.EncodeToString([]byte(strconv.FormatInt(id, 10)))
}

// DecodeCursor reverses EncodeCursor.
func DecodeCursor(cursor string) (int64, error) {
	raw, err := base64.RawURLEncoding.DecodeString(cursor)
	if err != nil {
		return 0, err
	}
	return strconv.ParseInt(string(raw), 10, 64)
}
''')
tok_a = sub(tok_b, '	"encoding/base64"\n	"strconv"\n', '	"encoding/base64"\n	"errors"\n	"fmt"\n	"strconv"\n')
tok_a = sub(tok_a, "// DecodeCursor reverses", "// ErrBadCursor is returned for cursors this package did not produce.\nvar ErrBadCursor = errors.New(\"paging: bad cursor\")\n\n// DecodeCursor reverses")
tok_a = sub(tok_a, "func DecodeCursor(cursor string) (int64, error) {", "func DecodeCursor(cursor string, max int64) (int64, error) {")
tok_a = sub(tok_a, "		return 0, err\n	}\n	return strconv.ParseInt(string(raw), 10, 64)\n",
            "		return 0, fmt.Errorf(\"%w: %v\", ErrBadCursor, err)\n	}\n	id, err := strconv.ParseInt(string(raw), 10, 64)\n"
            "	if err != nil || id < 0 || id > max {\n		return 0, ErrBadCursor\n	}\n	return id, nil\n")
lst_b = d('''
package catalog

import (
	"net/http"

	"example.com/shop/internal/paging"
)

func (a *API) list(w http.ResponseWriter, r *http.Request) {
	var after int64
	if c := r.URL.Query().Get("cursor"); c != "" {
		id, err := paging.DecodeCursor(c)
		if err != nil {
			http.Error(w, "bad cursor", http.StatusBadRequest)
			return
		}
		after = id
	}
	a.render(w, r, after)
}
''')
lst_a = sub(lst_b, '	"net/http"\n\n', '	"math"\n	"net/http"\n\n')
lst_a = sub(lst_a, "paging.DecodeCursor(c)", "paging.DecodeCursor(c, math.MaxInt64)")
tt_b = d('''
package paging

import "testing"

func TestRoundTrip(t *testing.T) {
	got, err := DecodeCursor(EncodeCursor(42))
	if err != nil || got != 42 {
		t.Fatalf("got %d, %v", got, err)
	}
}
''')
tt_a = sub(tt_b, 'import "testing"', 'import (\n	"errors"\n	"testing"\n)')
tt_a = sub(tt_a, "DecodeCursor(EncodeCursor(42))", "DecodeCursor(EncodeCursor(42), 100)")
tt_a += d('''

func TestRejectsOutOfRange(t *testing.T) {
	for _, cursor := range []string{EncodeCursor(-1), EncodeCursor(101), "!!"} {
		if _, err := DecodeCursor(cursor, 100); !errors.Is(err, ErrBadCursor) {
			t.Errorf("%q: got %v", cursor, err)
		}
	}
}
''')
write_case("p11_cursor_bounds", set_=H, title="fix: reject out-of-range pagination cursors",
           description="Hand-crafted cursors with negative ids produced odd empty pages. DecodeCursor now takes an "
                       "upper bound and returns a typed error. Only the catalog list uses it.",
           expected="pass",
           notes="An exported signature changes, but the package is under internal/ so no other module can import it, "
                 "and the single caller is updated with identical behaviour for valid cursors.",
           files=[("internal/paging/cursor.go", tok_b, tok_a), ("internal/catalog/list.go", lst_b, lst_a),
                  ("internal/paging/cursor_test.go", tt_b, tt_a)])

# p12 ------------------------------------------------------------------------------------------
fl_b = d('''
package flags

import (
	"context"
	"sync"
	"time"
)

// Set holds the feature flags most recently loaded from the config service.
type Set struct {
	mu     sync.RWMutex
	values map[string]bool
	source Source
}

func New(source Source) *Set {
	return &Set{source: source, values: map[string]bool{}}
}

// Enabled is called on every request.
func (s *Set) Enabled(name string) bool {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return s.values[name]
}

// Refresh reloads all flags; a failed load keeps the previous values.
func (s *Set) Refresh(ctx context.Context) error {
	next, err := s.source.Load(ctx)
	if err != nil {
		return err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	clear(s.values)
	for k, v := range next {
		s.values[k] = v
	}
	return nil
}

// Watch refreshes until ctx is done.
func (s *Set) Watch(ctx context.Context, every time.Duration) {
	t := time.NewTicker(every)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			_ = s.Refresh(ctx)
		}
	}
}
''')
fl_a = sub(fl_b, '	"context"\n	"sync"\n	"time"\n', '	"context"\n	"maps"\n	"sync/atomic"\n	"time"\n')
fl_a = sub(fl_a, "	mu     sync.RWMutex\n	values map[string]bool\n", "	values atomic.Pointer[map[string]bool]\n")
fl_a = sub(fl_a, "	return &Set{source: source, values: map[string]bool{}}\n",
           "	s := &Set{source: source}\n	s.values.Store(&map[string]bool{})\n	return s\n")
fl_a = sub(fl_a, "	s.mu.RLock()\n	defer s.mu.RUnlock()\n	return s.values[name]\n", "	return (*s.values.Load())[name]\n")
fl_a = sub(fl_a, "	s.mu.Lock()\n	defer s.mu.Unlock()\n	clear(s.values)\n	for k, v := range next {\n		s.values[k] = v\n	}\n",
           "	snapshot := maps.Clone(next)\n	s.values.Store(&snapshot)\n")
ft = d('''
package flags

import (
	"context"
	"sync"
	"testing"
)

type fixed map[string]bool

func (f fixed) Load(context.Context) (map[string]bool, error) { return f, nil }

func TestConcurrentReadAndRefresh(t *testing.T) {
	s := New(fixed{"beta": true})
	var wg sync.WaitGroup
	for i := 0; i < 8; i++ {
		wg.Add(2)
		go func() { defer wg.Done(); _ = s.Enabled("beta") }()
		go func() { defer wg.Done(); _ = s.Refresh(context.Background()) }()
	}
	wg.Wait()
	if !s.Enabled("beta") {
		t.Fatal("beta should be enabled")
	}
}
''')
write_case("p12_flag_snapshot", set_=H, title="perf(flags): lock-free flag reads",
           description="The RWMutex in `Enabled` showed up in CPU profiles. Refresh now publishes a fresh immutable "
                       "map through an atomic pointer. Tests run with -race.",
           expected="pass",
           notes="Removing a mutex looks risky, but this is correct copy-on-write: the published map is a clone that "
                 "is never mutated, and the pointer is initialised in the constructor.",
           files=[("internal/flags/set.go", fl_b, fl_a), ("internal/flags/set_test.go", None, ft)])

# ============================================================================ C#

# p13 ------------------------------------------------------------------------------------------
ev_b = d('''
    namespace Ledger.Domain.Events;

    public sealed record FundsReserved
    {
        public required Guid AccountId { get; init; }
        public required Guid ReservationId { get; init; }
        public decimal Amount { get; init; }
        public string Currency { get; init; } = "EUR";
        public DateTimeOffset OccurredAt { get; init; }
    }
''')
ev_a = sub(ev_b, "public decimal Amount { get; init; }", "public decimal ReservedAmount { get; init; }")
acc_b = d('''
    using Ledger.Domain.Events;

    namespace Ledger.Domain;

    public sealed class Account
    {
        private readonly Dictionary<Guid, decimal> _holds = new();

        public decimal Balance { get; private set; }
        public decimal Available => Balance - _holds.Values.Sum();

        public void Apply(FundsDeposited e) => Balance += e.Amount;

        public void Apply(FundsReserved e) => _holds[e.ReservationId] = e.Amount;

        public void Apply(ReservationReleased e) => _holds.Remove(e.ReservationId);

        public FundsReserved Reserve(Guid accountId, decimal amount, DateTimeOffset now)
        {
            if (amount <= 0 || amount > Available)
            {
                throw new InsufficientFundsException(accountId, amount);
            }

            return new FundsReserved
            {
                AccountId = accountId,
                ReservationId = Guid.NewGuid(),
                Amount = amount,
                OccurredAt = now,
            };
        }
    }
''')
acc_a = sub(acc_b, "_holds[e.ReservationId] = e.Amount;", "_holds[e.ReservationId] = e.ReservedAmount;")
acc_a = sub(acc_a, "            Amount = amount,\n", "            ReservedAmount = amount,\n")
store = d('''
    using System.Text.Json;

    namespace Ledger.Infrastructure;

    public sealed class EventSerializer
    {
        private static readonly JsonSerializerOptions Options = new(JsonSerializerDefaults.Web);

        public string Write(object @event) => JsonSerializer.Serialize(@event, @event.GetType(), Options);

        public object Read(string typeName, string json) =>
            JsonSerializer.Deserialize(json, EventTypes.Resolve(typeName), Options)
            ?? throw new InvalidOperationException($"Empty event body for {typeName}");
    }
''')
store_a = sub(store, "    private static readonly JsonSerializerOptions Options = new(JsonSerializerDefaults.Web);\n",
              "    private static readonly JsonSerializerOptions Options = new(JsonSerializerDefaults.Web)\n    {\n        DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull,\n    };\n")
tst_b = d('''
    using Ledger.Domain;
    using Ledger.Domain.Events;
    using Xunit;

    namespace Ledger.Tests;

    public class AccountTests
    {
        [Fact]
        public void Reservation_reduces_available_funds()
        {
            var id = Guid.NewGuid();
            var account = new Account();
            account.Apply(new FundsDeposited { AccountId = id, Amount = 100m });

            account.Apply(account.Reserve(id, 40m, DateTimeOffset.UnixEpoch));

            Assert.Equal(60m, account.Available);
        }
    }
''')
tst_a = sub(tst_b, "        Assert.Equal(60m, account.Available);\n", "        Assert.Equal(60m, account.Available);\n        Assert.Equal(100m, account.Balance);\n")
write_case("p13_reservation_naming", set_=H, title="refactor: clearer naming on the reservation event",
           description="`Amount` on FundsReserved kept being confused with the deposit amount during review of the "
                       "settlement work. Renamed it and tidied the serializer options.",
           expected="fail",
           notes="Events already in the store carry `amount`; after the rename they replay with ReservedAmount = 0, so "
                 "existing holds vanish and reserved money becomes spendable again.",
           files=[("src/Ledger.Domain/Events/FundsReserved.cs", ev_b, ev_a),
                  ("src/Ledger.Domain/Account.cs", acc_b, acc_a),
                  ("src/Ledger.Infrastructure/EventSerializer.cs", store, store_a),
                  ("tests/Ledger.Tests/AccountTests.cs", tst_b, tst_a)])

# p14 ------------------------------------------------------------------------------------------
proj = d('''
    <Project Sdk="Microsoft.NET.Sdk">
      <PropertyGroup>
        <TargetFrameworks>net8.0;netstandard2.0</TargetFrameworks>
        <PackageId>Acme.Storage.Blobs</PackageId>
        <Version>4.2.0</Version>
        <IsPackable>true</IsPackable>
        <Description>Blob storage client shared by Acme services and partners.</Description>
      </PropertyGroup>
    </Project>
''')
proj_a = sub(proj, "<Version>4.2.0</Version>", "<Version>4.2.1</Version>")
bc_b = d('''
    namespace Acme.Storage.Blobs;

    public class BlobClient
    {
        private readonly IBlobTransport _transport;

        public BlobClient(IBlobTransport transport) => _transport = transport;

        public Task UploadAsync(string container, string name, Stream content)
        {
            Validate(container, name);
            return _transport.PutAsync(container, name, content, CancellationToken.None);
        }

        public Task<Stream> DownloadAsync(string container, string name)
        {
            Validate(container, name);
            return _transport.GetAsync(container, name, CancellationToken.None);
        }

        public Task DeleteAsync(string container, string name)
        {
            Validate(container, name);
            return _transport.DeleteAsync(container, name, CancellationToken.None);
        }

        private static void Validate(string container, string name)
        {
            if (string.IsNullOrWhiteSpace(container)) throw new ArgumentException("Required", nameof(container));
            if (string.IsNullOrWhiteSpace(name)) throw new ArgumentException("Required", nameof(name));
        }
    }
''')
bc_a = bc_b
for sig in ["UploadAsync(string container, string name, Stream content", "DownloadAsync(string container, string name",
            "DeleteAsync(string container, string name"]:
    bc_a = sub(bc_a, "public Task" + ("<Stream>" if sig.startswith("Download") else "") + " " + sig + ")",
               "public Task" + ("<Stream>" if sig.startswith("Download") else "") + " " + sig + ", CancellationToken cancellationToken = default)")
bc_a = bc_a.replace("CancellationToken.None", "cancellationToken")
ts = d('''
    using Xunit;

    namespace Acme.Storage.Blobs.Tests;

    public class CancellationTests
    {
        [Fact]
        public async Task Upload_passes_the_token_to_the_transport()
        {
            var transport = new RecordingTransport();
            using var cts = new CancellationTokenSource();

            await new BlobClient(transport).UploadAsync("c", "n", Stream.Null, cts.Token);

            Assert.Equal(cts.Token, transport.LastToken);
        }
    }
''')
write_case("p14_cancellation_tokens", set_=H, title="fix: honour cancellation in BlobClient",
           description="Callers could not cancel slow transfers. Each operation now accepts an optional token, so "
                       "existing code compiles unchanged. Patch release.",
           expected="review",
           notes="Optional parameters are source compatible but change the method signatures in the binary; assemblies "
                 "compiled against 4.2.0 that get 4.2.1 transitively hit MissingMethodException. Overloads are needed.",
           files=[("src/Acme.Storage.Blobs/BlobClient.cs", bc_b, bc_a),
                  ("src/Acme.Storage.Blobs/Acme.Storage.Blobs.csproj", proj, proj_a),
                  ("tests/Acme.Storage.Blobs.Tests/CancellationTests.cs", None, ts)])

# p15 ------------------------------------------------------------------------------------------
ctl = d('''
    using Microsoft.AspNetCore.Authorization;
    using Microsoft.AspNetCore.Mvc;

    namespace Portal.Accounts;

    [ApiController]
    [Route("api/account")]
    [Authorize]
    public sealed class AccountController : ControllerBase
    {
        private readonly IProfileService _profiles;

        public AccountController(IProfileService profiles) => _profiles = profiles;

        [HttpGet]
        public async Task<ActionResult<ProfileDto>> Get(CancellationToken ct) =>
            await _profiles.GetAsync(User.GetUserId(), ct);
    }
''')
ctl_a = sub(ctl, "    private readonly IProfileService _profiles;\n\n    public AccountController(IProfileService profiles) => _profiles = profiles;\n",
            "    private readonly IProfileService _profiles;\n    private readonly AccountErasureService _erasure;\n\n"
            "    public AccountController(IProfileService profiles, AccountErasureService erasure)\n    {\n        _profiles = profiles;\n        _erasure = erasure;\n    }\n")
ctl_a = sub(ctl_a, "        await _profiles.GetAsync(User.GetUserId(), ct);\n",
            "        await _profiles.GetAsync(User.GetUserId(), ct);\n\n    [HttpDelete]\n    public async Task<IActionResult> Erase(CancellationToken ct)\n    {\n        var report = await _erasure.EraseAsync(User.GetUserId(), ct);\n        return Ok(report);\n    }\n")
er = d('''
    using Microsoft.EntityFrameworkCore;

    namespace Portal.Accounts;

    public sealed record ErasureReport(bool Profile, bool Uploads, bool SupportTickets, bool MarketingContacts);

    public sealed class AccountErasureService
    {
        private readonly PortalDbContext _db;
        private readonly ILogger<AccountErasureService> _log;

        public AccountErasureService(PortalDbContext db, ILogger<AccountErasureService> log)
        {
            _db = db;
            _log = log;
        }

        public async Task<ErasureReport> EraseAsync(Guid userId, CancellationToken ct)
        {
            await _db.Profiles.Where(p => p.UserId == userId).ExecuteDeleteAsync(ct);

            var uploads = await EraseUploadsAsync(userId, ct);
            var tickets = await EraseSupportTicketsAsync(userId, ct);
            var marketing = await EraseMarketingContactsAsync(userId, ct);

            _log.LogInformation("Erasure completed for {UserId}", userId);
            return new ErasureReport(true, uploads, tickets, marketing);
        }

        private Task<bool> EraseUploadsAsync(Guid userId, CancellationToken ct) => Task.FromResult(true);

        private Task<bool> EraseSupportTicketsAsync(Guid userId, CancellationToken ct) => Task.FromResult(true);

        private Task<bool> EraseMarketingContactsAsync(Guid userId, CancellationToken ct) => Task.FromResult(true);
    }
''')
prog = d('''
    var builder = WebApplication.CreateBuilder(args);

    builder.Services.AddControllers();
    builder.Services.AddDbContext<PortalDbContext>();
    builder.Services.AddScoped<IProfileService, ProfileService>();

    var app = builder.Build();
    app.UseAuthentication();
    app.UseAuthorization();
    app.MapControllers();
    app.Run();
''')
prog_a = sub(prog, "builder.Services.AddScoped<IProfileService, ProfileService>();\n",
             "builder.Services.AddScoped<IProfileService, ProfileService>();\nbuilder.Services.AddScoped<AccountErasureService>();\n")
write_case("p15_account_erasure", set_=H, title="feat: self-service account erasure (GDPR article 17)",
           description="Users can now erase their account from the portal. The endpoint removes their profile, uploads, "
                       "support tickets and marketing contacts and returns a report for the confirmation screen.",
           expected="fail",
           notes="Only the profile is deleted; the other three steps are empty methods that report success, so users "
                 "and compliance are told data was erased when it was not.",
           files=[("src/Portal/Accounts/AccountErasureService.cs", None, er),
                  ("src/Portal/Accounts/AccountController.cs", ctl, ctl_a), ("src/Portal/Program.cs", prog, prog_a)])

# p16 ------------------------------------------------------------------------------------------
dto = d('''
    using System.Text.Json.Serialization;

    namespace Booking.Api.Contracts;

    public sealed record ReservationResponse
    {
        [JsonPropertyName("id")]
        public required Guid Id { get; init; }

        public required DateOnly CheckIn { get; init; }

        public required DateOnly CheckOut { get; init; }

        public int Pax { get; init; }

        public string? Notes { get; init; }
    }
''')
dto_a = sub(dto, "    public int Pax { get; init; }\n", "    [JsonPropertyName(\"pax\")]\n    public int GuestCount { get; init; }\n")
mp = d('''
    using Booking.Api.Contracts;
    using Booking.Domain;

    namespace Booking.Api.Mapping;

    internal static class ReservationMapping
    {
        public static ReservationResponse ToResponse(this Reservation reservation) => new()
        {
            Id = reservation.Id,
            CheckIn = reservation.Stay.Start,
            CheckOut = reservation.Stay.End,
            Pax = reservation.Guests.Count,
            Notes = reservation.Notes,
        };
    }
''')
mp_a = sub(mp, "Pax = reservation.Guests.Count,", "GuestCount = reservation.Guests.Count,")
ct = d(r'''
    using System.Text.Json;
    using Booking.Api.Contracts;
    using Xunit;

    namespace Booking.Api.Tests;

    public class ContractTests
    {
        [Fact]
        public void Guest_count_keeps_its_wire_name()
        {
            var response = new ReservationResponse
            {
                Id = Guid.Empty,
                CheckIn = new DateOnly(2026, 5, 1),
                CheckOut = new DateOnly(2026, 5, 3),
                GuestCount = 2,
            };

            var json = JsonSerializer.Serialize(response, new JsonSerializerOptions(JsonSerializerDefaults.Web));

            Assert.Contains("\"pax\":2", json);
        }
    }
''')
write_case("p16_guest_count", set_=H, title="refactor: rename Pax to GuestCount",
           description="New joiners never know what `Pax` means. Renamed the property in code; the JSON field stays "
                       "`pax` and there is now a test pinning that.",
           expected="pass",
           notes="A contract property is renamed but JsonPropertyName keeps the wire format identical, verified by a test.",
           files=[("src/Booking.Api/Contracts/ReservationResponse.cs", dto, dto_a),
                  ("src/Booking.Api/Mapping/ReservationMapping.cs", mp, mp_a),
                  ("tests/Booking.Api.Tests/ContractTests.cs", None, ct)])

# p17 ------------------------------------------------------------------------------------------
tr = d(r'''
    using System.Text.RegularExpressions;

    namespace Notify.Templates;

    public sealed class TemplateRenderer
    {
        private readonly ITemplateStore _store;

        public TemplateRenderer(ITemplateStore store) => _store = store;

        public string Render(string templateName, IReadOnlyDictionary<string, string> values)
        {
            var template = _store.Get(templateName);
            var placeholder = new Regex(@"\{\{\s*(\w+)\s*\}\}", RegexOptions.Compiled);

            return placeholder.Replace(template.Body, match =>
                values.TryGetValue(match.Groups[1].Value, out var value) ? value : match.Value);
        }
    }
''')
tr_a = d(r'''
    using System.Collections.Concurrent;
    using System.Text.RegularExpressions;

    namespace Notify.Templates;

    public sealed partial class TemplateRenderer
    {
        // Parsed once per template revision; entries are immutable.
        private static readonly ConcurrentDictionary<(string Name, int Revision), Segment[]> Parsed = new();

        private readonly ITemplateStore _store;

        public TemplateRenderer(ITemplateStore store) => _store = store;

        public string Render(string templateName, IReadOnlyDictionary<string, string> values)
        {
            var template = _store.Get(templateName);
            var segments = Parsed.GetOrAdd((template.Name, template.Revision), _ => Parse(template.Body));

            return string.Concat(segments.Select(segment =>
                segment.Key is null ? segment.Text
                : values.TryGetValue(segment.Key, out var value) ? value
                : segment.Text));
        }

        private static Segment[] Parse(string body)
        {
            var segments = new List<Segment>();
            var position = 0;
            foreach (Match match in Placeholder().Matches(body))
            {
                segments.Add(new Segment(body[position..match.Index], null));
                segments.Add(new Segment(match.Value, match.Groups[1].Value));
                position = match.Index + match.Length;
            }

            segments.Add(new Segment(body[position..], null));
            return segments.ToArray();
        }

        [GeneratedRegex(@"\{\{\s*(\w+)\s*\}\}")]
        private static partial Regex Placeholder();

        private sealed record Segment(string Text, string? Key);
    }
''')
tt = d('''
    using Xunit;

    namespace Notify.Templates.Tests;

    public class TemplateRendererTests
    {
        [Fact]
        public void Values_are_not_cached_between_renders()
        {
            var renderer = new TemplateRenderer(new InMemoryTemplateStore("hello", 1, "Hi {{ name }}!"));

            Assert.Equal("Hi Ada!", renderer.Render("hello", new Dictionary<string, string> { ["name"] = "Ada" }));
            Assert.Equal("Hi Bo!", renderer.Render("hello", new Dictionary<string, string> { ["name"] = "Bo" }));
        }

        [Fact]
        public void Unknown_placeholders_are_left_in_place()
        {
            var renderer = new TemplateRenderer(new InMemoryTemplateStore("raw", 1, "{{ missing }}"));

            Assert.Equal("{{ missing }}", renderer.Render("raw", new Dictionary<string, string>()));
        }
    }
''')
write_case("p17_template_cache", set_=H, title="perf: parse notification templates once",
           description="Building a compiled Regex on every render dominated the digest job. Templates are now split "
                       "into segments once per revision and reused.",
           expected="pass",
           notes="Adds process-wide static state, but it is a ConcurrentDictionary of immutable parse results keyed by "
                 "name and revision; no per-request values are cached.",
           files=[("src/Notify/Templates/TemplateRenderer.cs", tr, tr_a),
                  ("tests/Notify.Tests/TemplateRendererTests.cs", None, tt)])

# p18 ------------------------------------------------------------------------------------------
en = d('''
    namespace Helpdesk.Tickets;

    // Persisted as int.
    public enum TicketPriority
    {
        Low = 0,
        Normal = 1,
        High = 2,
    }
''')
en_a = sub(en, "    High = 2,\n", "    High = 2,\n    Urgent = 3,\n")
sla = d('''
    namespace Helpdesk.Tickets;

    public static class SlaPolicy
    {
        public static TimeSpan FirstResponse(TicketPriority priority) => priority switch
        {
            TicketPriority.Low => TimeSpan.FromHours(48),
            TicketPriority.Normal => TimeSpan.FromHours(24),
            TicketPriority.High => TimeSpan.FromHours(4),
            _ => throw new ArgumentOutOfRangeException(nameof(priority)),
        };
    }
''')
sla_a = sub(sla, "        TicketPriority.High => TimeSpan.FromHours(4),\n",
            "        TicketPriority.High => TimeSpan.FromHours(4),\n        TicketPriority.Urgent => TimeSpan.FromHours(1),\n")
tt = d('''
    using Helpdesk.Tickets;
    using Xunit;

    namespace Helpdesk.Tests;

    public class SlaPolicyTests
    {
        [Theory]
        [InlineData(TicketPriority.Low, 48)]
        [InlineData(TicketPriority.Normal, 24)]
        [InlineData(TicketPriority.High, 4)]
        public void First_response_window(TicketPriority priority, int hours)
        {
            Assert.Equal(TimeSpan.FromHours(hours), SlaPolicy.FirstResponse(priority));
        }
    }
''')
tt_a = sub(tt, "    [InlineData(TicketPriority.High, 4)]\n", "    [InlineData(TicketPriority.High, 4)]\n    [InlineData(TicketPriority.Urgent, 1)]\n")
write_case("p18_urgent_priority", set_=H, title="feat: add Urgent ticket priority",
           description="Enterprise contracts include a one-hour first response. Adds an Urgent priority with that SLA. "
                       "The queue already sorts by the numeric value.",
           expected="pass",
           notes="A persisted enum gains a member appended with a new explicit value; existing rows keep their meaning "
                 "and the only switch is updated and tested.",
           files=[("src/Helpdesk/Tickets/TicketPriority.cs", en, en_a), ("src/Helpdesk/Tickets/SlaPolicy.cs", sla, sla_a),
                  ("tests/Helpdesk.Tests/SlaPolicyTests.cs", tt, tt_a)])

# ============================================================================ Java

# p19 ------------------------------------------------------------------------------------------
cart = d('''
    package com.example.shop.cart;

    import java.io.Serializable;
    import java.util.ArrayList;
    import java.util.List;

    /** Session-scoped basket, replicated through Spring Session. */
    public class Cart implements Serializable {

        private final List<CartLine> lines = new ArrayList<>();
        private String currency = "EUR";

        public void add(CartLine line) {
            lines.add(line);
        }

        public List<CartLine> lines() {
            return List.copyOf(lines);
        }

        public String currency() {
            return currency;
        }

        public long totalCents() {
            return lines.stream().mapToLong(CartLine::totalCents).sum();
        }
    }
''')
cart_a = sub(cart, '    private String currency = "EUR";\n', '    private String currency = "EUR";\n    private String couponCode;\n')
cart_a = sub(cart_a, "    public long totalCents() {\n", "    public void applyCoupon(String code) {\n        this.couponCode = code == null ? null : code.trim().toUpperCase(java.util.Locale.ROOT);\n    }\n\n    public String couponCode() {\n        return couponCode;\n    }\n\n    public long totalCents() {\n")
cc = d('''
    package com.example.shop.cart;

    import jakarta.servlet.http.HttpSession;
    import org.springframework.web.bind.annotation.PostMapping;
    import org.springframework.web.bind.annotation.RequestBody;
    import org.springframework.web.bind.annotation.RequestMapping;
    import org.springframework.web.bind.annotation.RestController;

    @RestController
    @RequestMapping("/cart")
    class CartController {

        @PostMapping("/lines")
        Cart add(@RequestBody CartLine line, HttpSession session) {
            Cart cart = current(session);
            cart.add(line);
            session.setAttribute("cart", cart);
            return cart;
        }

        private Cart current(HttpSession session) {
            Cart cart = (Cart) session.getAttribute("cart");
            return cart != null ? cart : new Cart();
        }
    }
''')
cc_a = sub(cc, "    private Cart current(HttpSession session) {\n",
           "    @PostMapping(\"/coupon\")\n    Cart coupon(@RequestBody CouponRequest request, HttpSession session) {\n        Cart cart = current(session);\n        cart.applyCoupon(request.code());\n        session.setAttribute(\"cart\", cart);\n        return cart;\n    }\n\n    record CouponRequest(String code) {\n    }\n\n    private Cart current(HttpSession session) {\n")
ct = d('''
    package com.example.shop.cart;

    import static org.assertj.core.api.Assertions.assertThat;

    import org.junit.jupiter.api.Test;

    class CartCouponTest {

        @Test
        void couponCodesAreNormalised() {
            Cart cart = new Cart();
            cart.applyCoupon("  spring10 ");
            assertThat(cart.couponCode()).isEqualTo("SPRING10");
        }
    }
''')
write_case("p19_cart_coupon", set_=H, title="feat: remember the coupon code on the cart",
           description="First step of the spring campaign: the storefront can attach a coupon code to the cart. "
                       "Discount calculation follows in a separate PR.",
           expected="review", acceptable=["fail"],
           notes="Cart is Java-serialized into the replicated session without a serialVersionUID, so adding a field changes the computed "
                 "id; live sessions fail to deserialize during and after the rollout.",
           files=[("src/main/java/com/example/shop/cart/Cart.java", cart, cart_a),
                  ("src/main/java/com/example/shop/cart/CartController.java", cc, cc_a),
                  ("src/test/java/com/example/shop/cart/CartCouponTest.java", None, ct)])

# p20 ------------------------------------------------------------------------------------------
pr = d('''
    package io.acme.http.autoconfigure;

    import java.time.Duration;
    import org.springframework.boot.context.properties.ConfigurationProperties;

    /** Settings of the acme-http starter used by product services. */
    @ConfigurationProperties("acme.http")
    public class AcmeHttpProperties {

        /** Time allowed for a whole request. */
        private Duration timeout = Duration.ofSeconds(5);

        private int maxConnections = 50;

        public Duration getTimeout() {
            return timeout;
        }

        public void setTimeout(Duration timeout) {
            this.timeout = timeout;
        }

        public int getMaxConnections() {
            return maxConnections;
        }

        public void setMaxConnections(int maxConnections) {
            this.maxConnections = maxConnections;
        }
    }
''')
pr_a = sub(pr, "    /** Time allowed for a whole request. */\n    private Duration timeout = Duration.ofSeconds(5);\n",
           "    /** Time allowed to establish a connection. */\n    private Duration connectTimeout = Duration.ofSeconds(2);\n\n    /** Time allowed to wait for a response. */\n    private Duration responseTimeout = Duration.ofSeconds(5);\n")
pr_a = sub(pr_a, "    public Duration getTimeout() {\n        return timeout;\n    }\n\n    public void setTimeout(Duration timeout) {\n        this.timeout = timeout;\n    }\n",
           "    public Duration getConnectTimeout() {\n        return connectTimeout;\n    }\n\n    public void setConnectTimeout(Duration connectTimeout) {\n        this.connectTimeout = connectTimeout;\n    }\n\n    public Duration getResponseTimeout() {\n        return responseTimeout;\n    }\n\n    public void setResponseTimeout(Duration responseTimeout) {\n        this.responseTimeout = responseTimeout;\n    }\n")
ac = d('''
    package io.acme.http.autoconfigure;

    import org.springframework.boot.autoconfigure.AutoConfiguration;
    import org.springframework.boot.context.properties.EnableConfigurationProperties;
    import org.springframework.context.annotation.Bean;
    import reactor.netty.http.client.HttpClient;
    import reactor.netty.resources.ConnectionProvider;
    import io.netty.channel.ChannelOption;

    @AutoConfiguration
    @EnableConfigurationProperties(AcmeHttpProperties.class)
    public class AcmeHttpAutoConfiguration {

        @Bean
        HttpClient acmeHttpClient(AcmeHttpProperties properties) {
            ConnectionProvider pool = ConnectionProvider.create("acme", properties.getMaxConnections());
            return HttpClient.create(pool)
                    .responseTimeout(properties.getTimeout());
        }
    }
''')
ac_a = sub(ac, "                .responseTimeout(properties.getTimeout());\n",
           "                .option(ChannelOption.CONNECT_TIMEOUT_MILLIS, (int) properties.getConnectTimeout().toMillis())\n                .responseTimeout(properties.getResponseTimeout());\n")
rd = d('''
    # acme-http-spring-boot-starter

    Preconfigured HTTP client.

    | Property | Default |
    |---|---|
    | `acme.http.timeout` | `5s` |
    | `acme.http.max-connections` | `50` |
''')
rd_a = sub(rd, "| `acme.http.timeout` | `5s` |\n", "| `acme.http.connect-timeout` | `2s` |\n| `acme.http.response-timeout` | `5s` |\n")
write_case("p20_http_timeouts", set_=H, title="feat: separate connect and response timeouts",
           description="A single timeout made it impossible to fail fast on unreachable hosts while still allowing slow "
                       "reports. The starter now has one setting for each, documented in the README.",
           expected="review", acceptable=["fail"],
           notes="`acme.http.timeout` is removed from a shared starter; services that set it are silently ignored after "
                 "upgrading and fall back to 5s. No alias, deprecation or release note.",
           files=[("src/main/java/io/acme/http/autoconfigure/AcmeHttpProperties.java", pr, pr_a),
                  ("src/main/java/io/acme/http/autoconfigure/AcmeHttpAutoConfiguration.java", ac, ac_a),
                  ("README.md", rd, rd_a)])

# p21 ------------------------------------------------------------------------------------------
m = d('''
    ALTER TABLE shipments ADD COLUMN carrier_region VARCHAR(8);

    UPDATE shipments s
       SET carrier_region = c.region
      FROM carriers c
     WHERE c.id = s.carrier_id;

    CREATE INDEX idx_shipments_region_created ON shipments (carrier_region, created_at);
''')
ent = d('''
    package com.example.logistics.shipment;

    import jakarta.persistence.Column;
    import jakarta.persistence.Entity;
    import jakarta.persistence.Id;
    import jakarta.persistence.Table;
    import java.time.Instant;

    @Entity
    @Table(name = "shipments")
    public class Shipment {

        @Id
        private Long id;

        @Column(name = "carrier_id", nullable = false)
        private Long carrierId;

        @Column(name = "created_at", nullable = false)
        private Instant createdAt;

        public Long getId() {
            return id;
        }
    }
''')
ent_a = sub(ent, "    @Column(name = \"created_at\", nullable = false)\n",
            "    @Column(name = \"carrier_region\", length = 8)\n    private String carrierRegion;\n\n    @Column(name = \"created_at\", nullable = false)\n")
rp = d('''
    package com.example.logistics.shipment;

    import java.time.Instant;
    import java.util.List;
    import org.springframework.data.jpa.repository.JpaRepository;

    public interface ShipmentRepository extends JpaRepository<Shipment, Long> {

        List<Shipment> findByCarrierIdAndCreatedAtAfter(Long carrierId, Instant after);
    }
''')
rp_a = sub(rp, "    List<Shipment> findByCarrierIdAndCreatedAtAfter(Long carrierId, Instant after);\n",
           "    List<Shipment> findByCarrierIdAndCreatedAtAfter(Long carrierId, Instant after);\n\n    List<Shipment> findByCarrierRegionAndCreatedAtAfter(String carrierRegion, Instant after);\n")
write_case("p21_region_reporting", set_=H, title="feat: query shipments by carrier region",
           description="Regional ops dashboards join shipments to carriers on every load. This copies the region onto "
                       "the shipment, backfills it and adds an index. For context, shipments has about 40M rows, which is why the join is slow.",
           expected="review", acceptable=["fail"],
           notes="One transaction rewrites every row of a 40M-row live table and builds a non-concurrent index, blocking "
                 "writes; new inserts also never set the column. Needs a batched plan.",
           files=[("src/main/resources/db/migration/V42__shipment_region.sql", None, m),
                  ("src/main/java/com/example/logistics/shipment/Shipment.java", ent, ent_a),
                  ("src/main/java/com/example/logistics/shipment/ShipmentRepository.java", rp, rp_a)])

# p22 ------------------------------------------------------------------------------------------
repo = d('''
    package com.example.tickets.inventory;

    import org.springframework.data.jpa.repository.JpaRepository;
    import org.springframework.data.jpa.repository.Modifying;
    import org.springframework.data.jpa.repository.Query;
    import org.springframework.data.repository.query.Param;

    public interface SeatPoolRepository extends JpaRepository<SeatPool, Long> {

        @Modifying
        @Query("update SeatPool p set p.available = p.available - :count "
                + "where p.id = :id and p.available >= :count")
        int take(@Param("id") long id, @Param("count") int count);
    }
''')
repo_a = d('''
    package com.example.tickets.inventory;

    import org.springframework.data.jpa.repository.JpaRepository;

    public interface SeatPoolRepository extends JpaRepository<SeatPool, Long> {
    }
''')
en = d('''
    package com.example.tickets.inventory;

    import jakarta.persistence.Entity;
    import jakarta.persistence.Id;

    @Entity
    public class SeatPool {

        @Id
        private Long id;

        private int available;

        public int getAvailable() {
            return available;
        }
    }
''')
en_a = sub(en, "    public int getAvailable() {\n        return available;\n    }\n",
           "    public int getAvailable() {\n        return available;\n    }\n\n    public void take(int count) {\n        if (count > available) {\n            throw new SoldOutException(id);\n        }\n        available -= count;\n    }\n")
sv = d('''
    package com.example.tickets.inventory;

    import org.springframework.stereotype.Service;
    import org.springframework.transaction.annotation.Transactional;

    @Service
    public class ReservationService {

        private final SeatPoolRepository pools;
        private final ReservationRepository reservations;

        public ReservationService(SeatPoolRepository pools, ReservationRepository reservations) {
            this.pools = pools;
            this.reservations = reservations;
        }

        @Transactional
        public Reservation reserve(long poolId, int count, long customerId) {
            if (pools.take(poolId, count) == 0) {
                throw new SoldOutException(poolId);
            }
            return reservations.save(new Reservation(poolId, customerId, count));
        }
    }
''')
sv_a = sub(sv, "        if (pools.take(poolId, count) == 0) {\n            throw new SoldOutException(poolId);\n        }\n",
           "        SeatPool pool = pools.findById(poolId).orElseThrow(() -> new SoldOutException(poolId));\n        pool.take(count);\n")
ut = d('''
    package com.example.tickets.inventory;

    import static org.assertj.core.api.Assertions.assertThatThrownBy;

    import org.junit.jupiter.api.Test;
    import org.springframework.test.util.ReflectionTestUtils;

    class SeatPoolTest {

        @Test
        void refusesToOversell() {
            SeatPool pool = new SeatPool();
            ReflectionTestUtils.setField(pool, "id", 1L);
            ReflectionTestUtils.setField(pool, "available", 2);

            assertThatThrownBy(() -> pool.take(3)).isInstanceOf(SoldOutException.class);
        }
    }
''')
write_case("p22_seat_domain_model", set_=H, title="refactor: move seat accounting into the domain model",
           description="The availability rule was hidden in a JPQL string and untestable. It now lives on SeatPool with "
                       "a plain unit test; dirty checking persists the change inside the same transaction.",
           expected="fail",
           notes="The atomic conditional update becomes read-modify-write with no lock or version column, so concurrent "
                 "buyers overwrite each other and seats are oversold.",
           files=[("src/main/java/com/example/tickets/inventory/ReservationService.java", sv, sv_a),
                  ("src/main/java/com/example/tickets/inventory/SeatPool.java", en, en_a),
                  ("src/main/java/com/example/tickets/inventory/SeatPoolRepository.java", repo, repo_a),
                  ("src/test/java/com/example/tickets/inventory/SeatPoolTest.java", None, ut)])

# p23 ------------------------------------------------------------------------------------------
pf = d('''
    package com.example.portal.session;

    import java.io.Serial;
    import java.io.Serializable;

    public final class UserPreferences implements Serializable {

        @Serial
        private static final long serialVersionUID = 1L;

        private String theme = "light";
        private int pageSize = 25;

        public String theme() {
            return theme;
        }

        public int pageSize() {
            return pageSize;
        }

        public void setTheme(String theme) {
            this.theme = theme;
        }

        public void setPageSize(int pageSize) {
            this.pageSize = Math.clamp(pageSize, 10, 100);
        }
    }
''')
pf_a = sub(pf, "    private int pageSize = 25;\n", "    private int pageSize = 25;\n    private String timeZone;\n")
pf_a = sub(pf_a, "    public void setTheme(String theme) {\n",
           "    public ZoneId zone() {\n        return timeZone == null ? ZoneOffset.UTC : ZoneId.of(timeZone);\n    }\n\n    public void setZone(ZoneId zone) {\n        this.timeZone = zone.getId();\n    }\n\n    public void setTheme(String theme) {\n")
pf_a = sub(pf_a, "import java.io.Serializable;\n", "import java.io.Serializable;\nimport java.time.ZoneId;\nimport java.time.ZoneOffset;\n")
tt = d('''
    package com.example.portal.session;

    import static org.assertj.core.api.Assertions.assertThat;

    import java.time.ZoneId;
    import java.time.ZoneOffset;
    import org.junit.jupiter.api.Test;

    class UserPreferencesTest {

        @Test
        void defaultsToUtcWhenUnset() {
            assertThat(new UserPreferences().zone()).isEqualTo(ZoneOffset.UTC);
        }

        @Test
        void remembersTheChosenZone() {
            UserPreferences preferences = new UserPreferences();
            preferences.setZone(ZoneId.of("Europe/Madrid"));
            assertThat(preferences.zone().getId()).isEqualTo("Europe/Madrid");
        }
    }
''')
write_case("p23_preference_timezone", set_=H, title="feat: per-user time zone preference",
           description="Stores the user's time zone with their other session preferences so timestamps can be shown "
                       "locally. Sessions created before this deploy show UTC.",
           expected="pass",
           notes="A serialized session class gains a field, but serialVersionUID is pinned, the change is "
                 "serialization compatible and the missing value is handled.",
           files=[("src/main/java/com/example/portal/session/UserPreferences.java", pf, pf_a),
                  ("src/test/java/com/example/portal/session/UserPreferencesTest.java", None, tt)])

# p24 ------------------------------------------------------------------------------------------
cf = d('''
    package com.example.mailer.config;

    import org.springframework.context.annotation.Bean;
    import org.springframework.context.annotation.Configuration;
    import org.springframework.core.env.Environment;

    @Configuration
    class SenderConfig {

        @Bean
        SenderSettings senderSettings(Environment env) {
            return new SenderSettings(
                    env.getRequiredProperty("mail.from"),
                    env.getProperty("mail.retries", Integer.class, 3));
        }
    }
''')
cf_a = sub(cf, "import org.springframework.context.annotation.Bean;\n", "import org.slf4j.Logger;\nimport org.slf4j.LoggerFactory;\nimport org.springframework.context.annotation.Bean;\n")
cf_a = sub(cf_a, "class SenderConfig {\n\n", "class SenderConfig {\n\n    private static final Logger log = LoggerFactory.getLogger(SenderConfig.class);\n\n")
cf_a = sub(cf_a, "                env.getRequiredProperty(\"mail.from\"),\n                env.getProperty(\"mail.retries\", Integer.class, 3));\n    }\n",
           "                env.getRequiredProperty(\"mail.from\"),\n                maxAttempts(env));\n    }\n\n"
           "    static int maxAttempts(Environment env) {\n        Integer attempts = env.getProperty(\"mail.max-attempts\", Integer.class);\n        if (attempts != null) {\n            return attempts;\n        }\n"
           "        Integer retries = env.getProperty(\"mail.retries\", Integer.class);\n        if (retries != null) {\n            log.warn(\"mail.retries is deprecated, use mail.max-attempts\");\n            return retries;\n        }\n        return 3;\n    }\n")
yml = d('''
    mail:
      from: no-reply@example.com
      retries: 3
''')
yml_a = sub(yml, "  retries: 3\n", "  max-attempts: 3\n")
tt = d('''
    package com.example.mailer.config;

    import static org.assertj.core.api.Assertions.assertThat;

    import org.junit.jupiter.api.Test;
    import org.springframework.mock.env.MockEnvironment;

    class SenderConfigTest {

        @Test
        void prefersTheNewKey() {
            MockEnvironment env = new MockEnvironment()
                    .withProperty("mail.max-attempts", "5")
                    .withProperty("mail.retries", "2");
            assertThat(SenderConfig.maxAttempts(env)).isEqualTo(5);
        }

        @Test
        void stillReadsTheOldKey() {
            MockEnvironment env = new MockEnvironment().withProperty("mail.retries", "2");
            assertThat(SenderConfig.maxAttempts(env)).isEqualTo(2);
        }

        @Test
        void defaultsToThree() {
            assertThat(SenderConfig.maxAttempts(new MockEnvironment())).isEqualTo(3);
        }
    }
''')
write_case("p24_max_attempts", set_=H, title="refactor: rename mail.retries to mail.max-attempts",
           description="The value has always been the total number of attempts, not retries. New key, with the old one "
                       "still honoured and a deprecation warning.",
           expected="pass",
           notes="A configuration key is renamed, but the old key is still read as a fallback with the same meaning and "
                 "default, and the behaviour is tested.",
           files=[("src/main/java/com/example/mailer/config/SenderConfig.java", cf, cf_a),
                  ("src/main/resources/application.yml", yml, yml_a),
                  ("src/test/java/com/example/mailer/config/SenderConfigTest.java", None, tt)])
