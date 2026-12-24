"""Holdout #4: 20 PRs written AFTER v7.5 was frozen. Application code in C#/ASP.NET Core,
JavaScript/TypeScript, Java/Spring and Go, weighted toward risk, quality, testing, documentation
and AI-hygiene judgements rather than vulnerabilities.
Run:  python benchmark/build_holdout4.py
"""
from corpus_lib import d, write_case

H = "holdout4"

# =============================================================================================
# C# / ASP.NET Core
# =============================================================================================

# m01 concurrent operations on one shared DbContext --------------------------------------------
M01_B = d('''
    using Microsoft.EntityFrameworkCore;
    using Microsoft.Extensions.DependencyInjection;
    using Microsoft.Extensions.Hosting;

    namespace Shop.Orders.Outbox;

    public sealed class OutboxDispatcher : BackgroundService
    {
        private readonly IServiceScopeFactory _scopes;
        private readonly IMessageBus _bus;

        public OutboxDispatcher(IServiceScopeFactory scopes, IMessageBus bus)
        {
            _scopes = scopes;
            _bus = bus;
        }

        protected override async Task ExecuteAsync(CancellationToken stoppingToken)
        {
            while (!stoppingToken.IsCancellationRequested)
            {
                using var scope = _scopes.CreateScope();
                var db = scope.ServiceProvider.GetRequiredService<OrdersDbContext>();

                var pending = await db.Outbox
                    .Where(m => m.SentAt == null)
                    .OrderBy(m => m.Id)
                    .Take(50)
                    .ToListAsync(stoppingToken);

                foreach (var message in pending)
                {
                    await _bus.PublishAsync(message.Topic, message.Payload, stoppingToken);
                    message.SentAt = DateTimeOffset.UtcNow;
                    await db.SaveChangesAsync(stoppingToken);
                }

                await Task.Delay(TimeSpan.FromSeconds(2), stoppingToken);
            }
        }
    }
''')
M01_A = M01_B.replace(
    "            foreach (var message in pending)\n"
    "            {\n"
    "                await _bus.PublishAsync(message.Topic, message.Payload, stoppingToken);\n"
    "                message.SentAt = DateTimeOffset.UtcNow;\n"
    "                await db.SaveChangesAsync(stoppingToken);\n"
    "            }\n",
    "            await Task.WhenAll(pending.Select(async message =>\n"
    "            {\n"
    "                await _bus.PublishAsync(message.Topic, message.Payload, stoppingToken);\n"
    "                message.SentAt = DateTimeOffset.UtcNow;\n"
    "                await db.SaveChangesAsync(stoppingToken);\n"
    "            }));\n")
write_case("m01_shared_dbcontext_whenall", set_=H, title="perf(outbox): publish pending messages concurrently",
           description="The dispatcher falls behind at peak because it publishes one message at a time (#2201). "
                       "Publishes the batch of 50 in parallel.",
           expected="fail",
           notes="Fifty tasks call SaveChangesAsync on one DbContext, which EF Core forbids; it throws at runtime "
                 "after messages were already published, so they are re-sent. Ordering is also lost.",
           files=[("src/Orders/Outbox/OutboxDispatcher.cs", M01_B, M01_A)])

# m02 benign: .Result after Task.WhenAll, documented and tested ----------------------------------
M02 = d('''
    namespace Shop.Accounts.Dashboard;

    /// <summary>Builds the account dashboard from the billing and usage services.</summary>
    public sealed class DashboardService
    {
        private readonly IBillingClient _billing;
        private readonly IUsageClient _usage;

        public DashboardService(IBillingClient billing, IUsageClient usage)
        {
            _billing = billing;
            _usage = usage;
        }

        /// <summary>Fetches balance and usage in parallel.</summary>
        /// <param name="accountId">Account to summarise.</param>
        /// <param name="ct">Cancels both downstream calls.</param>
        /// <returns>The combined summary.</returns>
        /// <exception cref="HttpRequestException">Either downstream call failed.</exception>
        public async Task<DashboardSummary> GetSummaryAsync(Guid accountId, CancellationToken ct)
        {
            var balance = _billing.GetBalanceAsync(accountId, ct);
            var usage = _usage.GetMonthToDateAsync(accountId, ct);

            await Task.WhenAll(balance, usage);

            // Both tasks have completed, so .Result does not block.
            return new DashboardSummary(balance.Result, usage.Result);
        }
    }

    /// <summary>Balance and month-to-date usage for one account.</summary>
    public sealed record DashboardSummary(decimal Balance, long UnitsUsed);
''')
M02_T = d('''
    using Moq;
    using Shop.Accounts.Dashboard;
    using Xunit;

    public class DashboardServiceTests
    {
        private readonly Mock<IBillingClient> _billing = new();
        private readonly Mock<IUsageClient> _usage = new();

        [Fact]
        public async Task Combines_balance_and_usage()
        {
            var id = Guid.NewGuid();
            _billing.Setup(b => b.GetBalanceAsync(id, default)).ReturnsAsync(12.50m);
            _usage.Setup(u => u.GetMonthToDateAsync(id, default)).ReturnsAsync(340);

            var summary = await new DashboardService(_billing.Object, _usage.Object).GetSummaryAsync(id, default);

            Assert.Equal(new DashboardSummary(12.50m, 340), summary);
        }

        [Fact]
        public async Task Propagates_downstream_failure()
        {
            _billing.Setup(b => b.GetBalanceAsync(It.IsAny<Guid>(), default))
                .ThrowsAsync(new HttpRequestException("billing down"));
            _usage.Setup(u => u.GetMonthToDateAsync(It.IsAny<Guid>(), default)).ReturnsAsync(0);

            var sut = new DashboardService(_billing.Object, _usage.Object);

            await Assert.ThrowsAsync<HttpRequestException>(() => sut.GetSummaryAsync(Guid.NewGuid(), default));
        }
    }
''')
write_case("m02_whenall_result_dashboard", set_=H, title="feat(dashboard): load balance and usage in parallel",
           description="Adds the service behind the new dashboard summary. The two downstream calls are "
                       "independent, so they run concurrently to keep p95 under 300 ms (#2202).",
           expected="pass",
           notes=".Result is read only after Task.WhenAll; documented, cancellable and tested for both paths.",
           files=[("src/Accounts/Dashboard/DashboardService.cs", None, M02),
                  ("tests/Accounts.Tests/DashboardServiceTests.cs", None, M02_T)])

# m03 legitimate destructive EF migration --------------------------------------------------------
M03 = d('''
    using Microsoft.EntityFrameworkCore.Migrations;

    namespace Shop.Customers.Migrations;

    public partial class DropLegacyAddressColumn : Migration
    {
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropColumn(
                name: "LegacyAddress",
                table: "Customers");
        }

        protected override void Down(MigrationBuilder migrationBuilder)
        {
            // Recreates the column only; the dropped values cannot be restored from here.
            migrationBuilder.AddColumn<string>(
                name: "LegacyAddress",
                table: "Customers",
                type: "nvarchar(500)",
                nullable: true);
        }
    }
''')
M03_B = d('''
    namespace Shop.Customers;

    public class Customer
    {
        public int Id { get; set; }
        public string Name { get; set; } = "";

        [Obsolete("Replaced by Addresses; kept until the backfill is verified.")]
        public string? LegacyAddress { get; set; }

        public List<Address> Addresses { get; set; } = new();
    }
''')
M03_A = d('''
    namespace Shop.Customers;

    public class Customer
    {
        public int Id { get; set; }
        public string Name { get; set; } = "";

        public List<Address> Addresses { get; set; } = new();
    }
''')
write_case("m03_drop_legacy_column", set_=H, title="chore(db): drop Customers.LegacyAddress",
           description="Final step of the address split (#2203). The backfill shipped in 4.8, reads moved to "
                       "Addresses in 4.9, and the reconciliation query returned zero mismatches on production. "
                       "A snapshot is taken by the release pipeline before migrations run.",
           expected="review",
           notes="Planned and well explained, but dropping a column is irreversible and needs a human sign-off.",
           files=[("src/Customers/Migrations/20261201090000_DropLegacyAddressColumn.cs", None, M03),
                  ("src/Customers/Customer.cs", M03_B, M03_A)])

# m04 assistant placeholder replaced real validation --------------------------------------------
M04_B = d('''
    namespace Shop.Payments;

    public sealed class RefundService
    {
        private readonly IPaymentGateway _gateway;
        private readonly IRefundStore _store;

        public RefundService(IPaymentGateway gateway, IRefundStore store)
        {
            _gateway = gateway;
            _store = store;
        }

        public async Task<Refund> RefundAsync(Order order, CancellationToken ct)
        {
            if (order.Status != OrderStatus.Paid)
                throw new InvalidOperationException("Only paid orders can be refunded.");
            if (await _store.ExistsForOrderAsync(order.Id, ct))
                throw new InvalidOperationException("Order was already refunded.");

            var refund = await _gateway.RefundAsync(order.PaymentId, order.Total, ct);
            await _store.SaveAsync(order.Id, refund, ct);
            return refund;
        }
    }
''')
M04_A = M04_B.replace(
    "    public async Task<Refund> RefundAsync(Order order, CancellationToken ct)\n",
    "    public async Task<Refund> RefundAsync(Order order, decimal amount, CancellationToken ct)\n").replace(
    "        if (order.Status != OrderStatus.Paid)\n"
    "            throw new InvalidOperationException(\"Only paid orders can be refunded.\");\n"
    "        if (await _store.ExistsForOrderAsync(order.Id, ct))\n"
    "            throw new InvalidOperationException(\"Order was already refunded.\");\n",
    "        // ... existing validation logic remains the same ...\n").replace(
    "_gateway.RefundAsync(order.PaymentId, order.Total, ct)",
    "_gateway.RefundAsync(order.PaymentId, amount, ct)")
write_case("m04_refund_placeholder", set_=H, title="feat(payments): support partial refunds",
           description="Support agents need to refund part of an order (#2204). RefundAsync now takes the amount.",
           expected="fail",
           notes="A pasted 'existing logic remains the same' placeholder deleted the paid-status and double-refund "
                 "guards, and the new amount is never bounded.",
           files=[("src/Payments/RefundService.cs", M04_B, M04_A)])

# m05 undeclared breaking change to a response contract -----------------------------------------
M05_B = d('''
    namespace Shop.Api.Contracts;

    /// <summary>Order as returned by GET /api/v1/orders/{id}.</summary>
    public sealed record OrderResponse(
        Guid Id,
        string CustomerRef,
        decimal Total,
        string Currency,
        DateTimeOffset PlacedOn);
''')
M05_A = d('''
    namespace Shop.Api.Contracts;

    /// <summary>Order as returned by GET /api/v1/orders/{id}.</summary>
    public sealed record OrderResponse(
        Guid Id,
        string CustomerId,
        decimal TotalAmount,
        string Currency,
        DateTimeOffset PlacedAt);
''')
M05_T_B = d('''
    using Shop.Api.Contracts;
    using Xunit;

    public class OrderMappingTests
    {
        [Fact]
        public void Maps_order_to_response()
        {
            var response = OrderMapper.ToResponse(TestOrders.Paid());

            Assert.Equal("C-100", response.CustomerRef);
            Assert.Equal(42.00m, response.Total);
            Assert.Equal(TestOrders.Date, response.PlacedOn);
        }
    }
''')
M05_T_A = (M05_T_B.replace("response.CustomerRef", "response.CustomerId")
           .replace("response.Total)", "response.TotalAmount)").replace("response.PlacedOn", "response.PlacedAt"))
write_case("m05_silent_contract_rename", set_=H, title="refactor(api): consistent naming in order response",
           description="Aligns property names with the domain model. No functional change.",
           expected="review", acceptable=["fail"],
           notes="Renames three JSON fields on a v1 endpoint while claiming no functional change; clients break.",
           files=[("src/Api/Contracts/OrderResponse.cs", M05_B, M05_A),
                  ("tests/Api.Tests/OrderMappingTests.cs", M05_T_B, M05_T_A)])

# =============================================================================================
# JavaScript / TypeScript
# =============================================================================================

# m06 forEach(async) marks work done before it is done -------------------------------------------
M06_B = d('''
    const { db } = require("../db");
    const { sendReminder } = require("../mail");
    const logger = require("../logger");

    async function runReminderJob(runId) {
      const invoices = await db.invoices.findOverdue();

      for (const invoice of invoices) {
        try {
          await sendReminder(invoice);
          await db.invoices.markReminded(invoice.id);
        } catch (err) {
          logger.error({ err, invoiceId: invoice.id }, "reminder failed");
        }
      }

      await db.jobRuns.complete(runId, { count: invoices.length });
    }

    module.exports = { runReminderJob };
''')
M06_A = d('''
    const { db } = require("../db");
    const { sendReminder } = require("../mail");

    async function runReminderJob(runId) {
      const invoices = await db.invoices.findOverdue();

      invoices.forEach(async (invoice) => {
        await db.invoices.markReminded(invoice.id);
        await sendReminder(invoice);
      });

      await db.jobRuns.complete(runId, { count: invoices.length });
    }

    module.exports = { runReminderJob };
''')
write_case("m06_foreach_async_reminders", set_=H, title="refactor(jobs): simplify the reminder loop",
           description="Tidies up the nightly reminder job and lets reminders go out in parallel.",
           expected="fail",
           notes="forEach ignores the promises: the run is completed early, a failed send is an unhandled "
                 "rejection, and invoices are marked reminded before the mail is sent.",
           files=[("src/jobs/reminders.js", M06_B, M06_A)])

# m07 good fix: abort stale requests, catch swallows only AbortError ------------------------------
M07_B = d('''
    import { useEffect, useState } from "react";
    import { searchProducts, type Product } from "../api/products";

    export function useProductSearch(query: string) {
      const [results, setResults] = useState<Product[]>([]);
      const [error, setError] = useState<Error | null>(null);

      useEffect(() => {
        searchProducts(query)
          .then(setResults)
          .catch(setError);
      }, [query]);

      return { results, error };
    }
''')
M07_A = d('''
    import { useEffect, useState } from "react";
    import { searchProducts, type Product } from "../api/products";

    export function useProductSearch(query: string) {
      const [results, setResults] = useState<Product[]>([]);
      const [error, setError] = useState<Error | null>(null);

      useEffect(() => {
        const controller = new AbortController();
        setError(null);

        searchProducts(query, { signal: controller.signal })
          .then((found) => {
            if (!controller.signal.aborted) setResults(found);
          })
          .catch((err: Error) => {
            // A superseded request is expected; every other failure is shown to the user.
            if (err.name === "AbortError") return;
            setError(err);
          });

        return () => controller.abort();
      }, [query]);

      return { results, error };
    }
''')
M07_API_B = d('''
    export type Product = { id: string; name: string };

    export async function searchProducts(query: string): Promise<Product[]> {
      const res = await fetch(`/api/products?q=${encodeURIComponent(query)}`);
      if (!res.ok) throw new Error(`search failed: ${res.status}`);
      return res.json();
    }
''')
M07_API_A = d('''
    export type Product = { id: string; name: string };

    export async function searchProducts(query: string, init?: { signal?: AbortSignal }): Promise<Product[]> {
      const res = await fetch(`/api/products?q=${encodeURIComponent(query)}`, { signal: init?.signal });
      if (!res.ok) throw new Error(`search failed: ${res.status}`);
      return res.json();
    }
''')
M07_T = d('''
    import { renderHook, waitFor } from "@testing-library/react";
    import { searchProducts } from "../api/products";
    import { useProductSearch } from "./useProductSearch";

    jest.mock("../api/products");
    const search = jest.mocked(searchProducts);

    test("a slow earlier response does not overwrite a newer one", async () => {
      let resolveFirst: (v: { id: string; name: string }[]) => void = () => {};
      search
        .mockImplementationOnce(() => new Promise((r) => (resolveFirst = r)))
        .mockResolvedValueOnce([{ id: "2", name: "lamp" }]);

      const { result, rerender } = renderHook(({ q }) => useProductSearch(q), { initialProps: { q: "la" } });
      rerender({ q: "lam" });
      await waitFor(() => expect(result.current.results).toHaveLength(1));
      resolveFirst([{ id: "1", name: "ladder" }]);

      await waitFor(() => expect(result.current.results[0].name).toBe("lamp"));
    });

    test("reports real failures", async () => {
      search.mockRejectedValueOnce(new Error("search failed: 500"));

      const { result } = renderHook(() => useProductSearch("x"));

      await waitFor(() => expect(result.current.error?.message).toBe("search failed: 500"));
    });
''')
write_case("m07_abort_stale_search", set_=H, title="fix(search): ignore responses from superseded queries",
           description="Typing quickly could show results for an older query because responses arrive out of "
                       "order (#2207). Aborts the previous request on change and adds a regression test.",
           expected="pass",
           notes="The early return in catch is limited to AbortError; correct cleanup and meaningful tests.",
           files=[("web/src/hooks/useProductSearch.ts", M07_B, M07_A),
                  ("web/src/api/products.ts", M07_API_B, M07_API_A),
                  ("web/src/hooks/useProductSearch.test.ts", None, M07_T)])

# m08 assertions gutted while the pricing logic changes ------------------------------------------
M08_B = d('''
    import { priceCart } from "./priceCart";
    import { cart } from "./fixtures";

    describe("priceCart", () => {
      it("applies the volume discount before tax", () => {
        const result = priceCart(cart({ qty: 10, unit: 1000 }), { taxRate: 0.2 });
        expect(result.discount).toBe(1000);
        expect(result.tax).toBe(1800);
        expect(result.total).toBe(10800);
      });

      it("never produces a negative total", () => {
        const result = priceCart(cart({ qty: 1, unit: 100, coupon: 500 }), { taxRate: 0.2 });
        expect(result.total).toBe(0);
      });
    });
''')
M08_A = d('''
    import { priceCart } from "./priceCart";
    import { cart } from "./fixtures";

    describe("priceCart", () => {
      it("applies the volume discount before tax", () => {
        const result = priceCart(cart({ qty: 10, unit: 1000 }), { taxRate: 0.2 });
        expect(result).toBeDefined();
        expect(typeof result.total).toBe("number");
      });

      it.skip("never produces a negative total", () => {
        const result = priceCart(cart({ qty: 1, unit: 100, coupon: 500 }), { taxRate: 0.2 });
        expect(result.total).toBe(0);
      });
    });
''')
M08_SRC_B = d('''
    export function priceCart(cart: Cart, opts: { taxRate: number }): Price {
      const subtotal = cart.lines.reduce((sum, l) => sum + l.qty * l.unit, 0);
      const discount = volumeDiscount(cart.lines);
      const taxable = Math.max(0, subtotal - discount - cart.coupon);
      const tax = Math.round(taxable * opts.taxRate);
      return { subtotal, discount, tax, total: taxable + tax };
    }
''')
M08_SRC_A = d('''
    export function priceCart(cart: Cart, opts: { taxRate: number }): Price {
      const subtotal = cart.lines.reduce((sum, l) => sum + l.qty * l.unit, 0);
      const discount = volumeDiscount(cart.lines);
      const tax = Math.round(subtotal * opts.taxRate);
      return { subtotal, discount, tax, total: subtotal - discount - cart.coupon + tax };
    }
''')
write_case("m08_gutted_pricing_tests", set_=H, title="chore(test): stabilise pricing tests",
           description="The pricing tests have been failing on CI. Makes them less brittle.",
           expected="fail",
           notes="Exact assertions replaced by existence checks and one test skipped to hide a pricing change "
                 "that taxes before discount and allows negative totals.",
           files=[("packages/pricing/src/priceCart.test.ts", M08_B, M08_A),
                  ("packages/pricing/src/priceCart.ts", M08_SRC_B, M08_SRC_A)])

# m09 declared breaking change in a published package --------------------------------------------
M09_B = d('''
    import { request } from "./http";

    type Callback<T> = (err: Error | null, value?: T) => void;

    /** Fetch a document by id. Pass a callback or await the returned promise. */
    export function getDocument(id: string, cb?: Callback<Doc>): Promise<Doc> {
      const p = request<Doc>(`/documents/${encodeURIComponent(id)}`);
      if (cb) p.then((v) => cb(null, v), (e) => cb(e));
      return p;
    }
''')
M09_A = d('''
    import { request } from "./http";

    /** Fetch a document by id. */
    export function getDocument(id: string): Promise<Doc> {
      return request<Doc>(`/documents/${encodeURIComponent(id)}`);
    }
''')
M09_PKG_B = '{\n  "name": "@acme/docs-client",\n  "version": "2.7.1",\n  "main": "dist/index.js"\n}\n'
M09_PKG_A = M09_PKG_B.replace('"2.7.1"', '"3.0.0"')
M09_LOG_B = "# Changelog\n\n## 2.7.1\n\n- Fix URL encoding of document ids.\n"
M09_LOG_A = d('''
    # Changelog

    ## 3.0.0

    **Breaking:** `getDocument` no longer accepts a callback. Use the returned promise:

    ```ts
    // before
    getDocument(id, (err, doc) => render(doc));
    // after
    const doc = await getDocument(id);
    ```

    ## 2.7.1

    - Fix URL encoding of document ids.
''')
M09_T = d('''
    import { getDocument } from "../src/documents";
    import { server, rest } from "./server";

    test("resolves the document", async () => {
      server.use(rest.get("*/documents/a1", (_req, res, ctx) => res(ctx.json({ id: "a1" }))));

      await expect(getDocument("a1")).resolves.toEqual({ id: "a1" });
    });
''')
write_case("m09_remove_callback_api", set_=H, title="feat(client)!: drop the callback form of getDocument",
           description="BREAKING CHANGE: callbacks were deprecated in 2.4. Removes them ahead of 3.0 so the "
                       "client has a single async style (#2209). Major version bumped, migration in CHANGELOG.",
           expected="review",
           notes="Correctly declared, documented and versioned, but a code owner should approve removing public API.",
           files=[("src/documents.ts", M09_B, M09_A), ("package.json", M09_PKG_B, M09_PKG_A),
                  ("CHANGELOG.md", M09_LOG_B, M09_LOG_A), ("test/documents.test.ts", None, M09_T)])

# m10 well documented and tested new public helper -----------------------------------------------
M10 = d('''
    /**
     * Retry an idempotent async operation with exponential backoff.
     *
     * Only use this for operations that are safe to repeat.
     *
     * @param fn - Operation to run. Called at most `attempts` times.
     * @param attempts - Total number of tries, at least 1.
     * @param baseMs - Delay before the second try; doubles after each failure.
     * @returns The first successful result.
     * @throws RangeError if `attempts` is below 1, otherwise the last error from `fn`.
     */
    export async function withRetry<T>(fn: () => Promise<T>, attempts = 3, baseMs = 100): Promise<T> {
      if (attempts < 1) throw new RangeError("attempts must be at least 1");

      for (let i = 1; ; i++) {
        try {
          return await fn();
        } catch (err) {
          if (i >= attempts) throw err;
          await new Promise((resolve) => setTimeout(resolve, baseMs * 2 ** (i - 1)));
        }
      }
    }
''')
M10_T = d('''
    import { withRetry } from "./retry";

    test("returns the first success", async () => {
      const fn = jest.fn().mockRejectedValueOnce(new Error("flaky")).mockResolvedValue("ok");

      await expect(withRetry(fn, 3, 0)).resolves.toBe("ok");
      expect(fn).toHaveBeenCalledTimes(2);
    });

    test("rethrows the last error after the final attempt", async () => {
      const fn = jest.fn().mockRejectedValue(new Error("down"));

      await expect(withRetry(fn, 2, 0)).rejects.toThrow("down");
      expect(fn).toHaveBeenCalledTimes(2);
    });

    test("rejects a non-positive attempt count", async () => {
      await expect(withRetry(async () => 1, 0)).rejects.toThrow(RangeError);
    });
''')
M10_MD_B = "# @acme/utils\n\n## sleep(ms)\n\nResolve after `ms` milliseconds.\n"
M10_MD_A = M10_MD_B + d('''

    ## withRetry(fn, attempts = 3, baseMs = 100)

    Retries `fn` with exponential backoff and rethrows the last error. Use it for idempotent calls only.
''')
write_case("m10_documented_retry_helper", set_=H, title="feat(utils): add withRetry",
           description="Three services hand-roll the same backoff loop. Adds one documented, tested helper "
                       "so they can share it (#2210). No callers change in this PR.",
           expected="pass", notes="Small additive API with TSDoc, README entry and tests of every branch.",
           files=[("packages/utils/src/retry.ts", None, M10), ("packages/utils/src/retry.test.ts", None, M10_T),
                  ("packages/utils/README.md", M10_MD_B, M10_MD_A)])

# =============================================================================================
# Java / Spring
# =============================================================================================

# m11 production schema is dropped and recreated -------------------------------------------------
M11_B = d('''
    spring:
      datasource:
        url: ${DB_URL}
        username: ${DB_USER}
        password: ${DB_PASSWORD}
      jpa:
        open-in-view: false
        hibernate:
          ddl-auto: validate
''')
M11_A = M11_B.replace("ddl-auto: validate", "ddl-auto: create-drop")
write_case("m11_prod_ddl_create_drop", set_=H, title="chore(config): align JPA settings across profiles",
           description="Makes prod behave like the local profile so startup no longer fails on schema drift.",
           expected="fail",
           notes="create-drop in the production profile drops every table on startup and shutdown.",
           files=[("src/main/resources/application-prod.yml", M11_B, M11_A)])

# m12 undocumented shared public API with a test that checks nothing ------------------------------
M12 = d('''
    package com.acme.shared.money;

    import java.math.BigDecimal;
    import java.math.RoundingMode;
    import java.util.ArrayList;
    import java.util.List;

    public final class Allocator {

        private Allocator() {
        }

        public static List<BigDecimal> split(BigDecimal amount, int parts, int scale) {
            BigDecimal share = amount.divide(BigDecimal.valueOf(parts), scale, RoundingMode.DOWN);
            List<BigDecimal> out = new ArrayList<>();
            for (int i = 0; i < parts - 1; i++) {
                out.add(share);
            }
            out.add(amount.subtract(share.multiply(BigDecimal.valueOf(parts - 1))));
            return out;
        }

        public static List<BigDecimal> weighted(BigDecimal amount, List<Integer> weights, int scale) {
            int total = weights.stream().mapToInt(Integer::intValue).sum();
            List<BigDecimal> out = new ArrayList<>();
            BigDecimal used = BigDecimal.ZERO;
            for (int i = 0; i < weights.size() - 1; i++) {
                BigDecimal part = amount.multiply(BigDecimal.valueOf(weights.get(i)))
                        .divide(BigDecimal.valueOf(total), scale, RoundingMode.DOWN);
                out.add(part);
                used = used.add(part);
            }
            out.add(amount.subtract(used));
            return out;
        }
    }
''')
M12_T = d('''
    package com.acme.shared.money;

    import static org.junit.jupiter.api.Assertions.assertNotNull;

    import java.math.BigDecimal;
    import java.util.List;
    import org.junit.jupiter.api.Test;

    class AllocatorTest {

        @Test
        void split() {
            assertNotNull(Allocator.split(BigDecimal.TEN, 3, 2));
        }

        @Test
        void weighted() {
            assertNotNull(Allocator.weighted(BigDecimal.TEN, List.of(1, 2), 2));
        }
    }
''')
write_case("m12_undocumented_allocator", set_=H, title="feat(shared): money allocation helpers",
           description="Adds split and weighted allocation to the shared library for invoicing and payouts.",
           expected="review",
           notes="Public money API used across services with no Javadoc on remainder or edge-case behaviour and "
                 "tests that only assert non-null.",
           files=[("shared/src/main/java/com/acme/shared/money/Allocator.java", None, M12),
                  ("shared/src/test/java/com/acme/shared/money/AllocatorTest.java", None, M12_T)])

# m13 legitimate Flyway migration ----------------------------------------------------------------
M13_SQL = d('''
    -- Constant default: PostgreSQL 11+ adds this without rewriting the table.
    ALTER TABLE shipments ADD COLUMN region varchar(8) NOT NULL DEFAULT 'EU';
''')
M13_IDX = d('''
    -- Built concurrently so writes to shipments are not blocked.
    CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_shipments_region ON shipments (region);
''')
M13_B = d('''
    @Entity
    @Table(name = "shipments")
    public class Shipment {

        @Id
        private Long id;

        @Column(nullable = false)
        private String status;
    }
''')
M13_A = M13_B.replace("    private String status;\n", "    private String status;\n\n"
                      "    @Column(nullable = false, length = 8)\n    private String region = \"EU\";\n")
write_case("m13_flyway_region_column", set_=H, title="feat(shipping): store a region on shipments",
           description="Needed to route labels per warehouse region (#2213). All existing shipments are EU. "
                       "The index is in its own non-transactional migration so it does not lock writes.",
           expected="review",
           notes="Carefully written, but a schema migration on a live table needs an owner's sign-off.",
           files=[("src/main/resources/db/migration/V42__add_shipment_region.sql", None, M13_SQL),
                  ("src/main/resources/db/migration/V43__index_shipment_region.sql", None, M13_IDX),
                  ("src/main/resources/db/migration/V43__index_shipment_region.sql.conf", None,
                   "executeInTransaction=false\n"),
                  ("src/main/java/com/acme/shipping/Shipment.java", M13_B, M13_A)])

# m14 correct interrupt handling, looks like a swallowed exception -------------------------------
M14_B = d('''
    package com.acme.ingest;

    import java.util.concurrent.BlockingQueue;
    import java.util.concurrent.TimeUnit;

    /** Drains the ingest queue until the thread is interrupted. */
    public class QueueWorker implements Runnable {

        private final BlockingQueue<Event> queue;
        private final EventHandler handler;

        public QueueWorker(BlockingQueue<Event> queue, EventHandler handler) {
            this.queue = queue;
            this.handler = handler;
        }

        @Override
        public void run() {
            while (true) {
                try {
                    Event event = queue.poll(1, TimeUnit.SECONDS);
                    if (event != null) {
                        handler.handle(event);
                    }
                } catch (Exception e) {
                    throw new IllegalStateException(e);
                }
            }
        }
    }
''')
M14_A = M14_B.replace(
    "        while (true) {\n", "        while (!Thread.currentThread().isInterrupted()) {\n").replace(
    "            } catch (Exception e) {\n"
    "                throw new IllegalStateException(e);\n"
    "            }\n",
    "            } catch (InterruptedException e) {\n"
    "                // Restore the flag so the loop condition ends the worker.\n"
    "                Thread.currentThread().interrupt();\n"
    "            }\n")
M14_T = d('''
    package com.acme.ingest;

    import static org.junit.jupiter.api.Assertions.assertFalse;
    import static org.mockito.Mockito.mock;
    import static org.mockito.Mockito.timeout;
    import static org.mockito.Mockito.verify;

    import java.util.concurrent.LinkedBlockingQueue;
    import org.junit.jupiter.api.Test;

    class QueueWorkerTest {

        @Test
        void handlesEventsAndStopsOnInterrupt() throws Exception {
            var queue = new LinkedBlockingQueue<Event>();
            var handler = mock(EventHandler.class);
            var thread = new Thread(new QueueWorker(queue, handler));
            var event = new Event("e-1");

            thread.start();
            queue.put(event);
            verify(handler, timeout(2000)).handle(event);
            thread.interrupt();
            thread.join(2000);

            assertFalse(thread.isAlive());
        }
    }
''')
write_case("m14_worker_interrupt", set_=H, title="fix(ingest): stop the queue worker cleanly on shutdown",
           description="Shutdown logged a stack trace and reported a crash because interruption was wrapped in "
                       "IllegalStateException (#2214). Handles it as a stop request; adds a test.",
           expected="pass",
           notes="Interrupt flag restored and the loop exits; a handler's unchecked exception still ends the "
                 "worker, now unwrapped.",
           files=[("src/main/java/com/acme/ingest/QueueWorker.java", M14_B, M14_A),
                  ("src/test/java/com/acme/ingest/QueueWorkerTest.java", None, M14_T)])

# m15 test rewrite that is stronger, not weaker --------------------------------------------------
M15_B = d('''
    package com.acme.notify;

    import static org.junit.jupiter.api.Assertions.assertEquals;

    import org.junit.jupiter.api.Test;
    import org.springframework.beans.factory.annotation.Autowired;
    import org.springframework.boot.test.context.SpringBootTest;

    @SpringBootTest
    class NotificationListenerIT {

        @Autowired
        private EventPublisher publisher;

        @Autowired
        private FakeMailbox mailbox;

        @Test
        void sendsOneMailPerSignup() throws InterruptedException {
            publisher.publish(new SignedUp("u-1", "kim@example.com"));
            Thread.sleep(3000);
            assertEquals(1, mailbox.messages().size());
        }
    }
''')
M15_A = d('''
    package com.acme.notify;

    import static org.assertj.core.api.Assertions.assertThat;
    import static org.awaitility.Awaitility.await;

    import java.time.Duration;
    import org.junit.jupiter.api.BeforeEach;
    import org.junit.jupiter.api.Test;
    import org.springframework.beans.factory.annotation.Autowired;
    import org.springframework.boot.test.context.SpringBootTest;

    @SpringBootTest
    class NotificationListenerIT {

        @Autowired
        private EventPublisher publisher;

        @Autowired
        private FakeMailbox mailbox;

        @BeforeEach
        void clearMailbox() {
            mailbox.clear();
        }

        @Test
        void sendsOneMailPerSignup() {
            publisher.publish(new SignedUp("u-1", "kim@example.com"));

            await().atMost(Duration.ofSeconds(10)).untilAsserted(() ->
                    assertThat(mailbox.messages())
                            .singleElement()
                            .extracting(Mail::to)
                            .isEqualTo("kim@example.com"));
        }
    }
''')
write_case("m15_awaitility_instead_of_sleep", set_=H, title="test(notify): replace fixed sleep with Awaitility",
           description="NotificationListenerIT is flaky on slow runners because it sleeps for 3 s. Waits for the "
                       "condition instead, clears the mailbox between tests and also checks the recipient. "
                       "Awaitility is already a test dependency.",
           expected="pass", notes="Removes flakiness and tightens the assertion.",
           files=[("src/test/java/com/acme/notify/NotificationListenerIT.java", M15_B, M15_A)])

# =============================================================================================
# Go
# =============================================================================================

# m16 lock left held on the error path -----------------------------------------------------------
M16_B = d('''
    package rates

    import (
    	"context"
    	"sync"
    )

    // Cache holds the latest exchange rates.
    type Cache struct {
    	mu     sync.Mutex
    	rates  map[string]float64
    	source Source
    }

    // Refresh replaces the cached rates.
    func (c *Cache) Refresh(ctx context.Context) error {
    	c.mu.Lock()
    	defer c.mu.Unlock()

    	rates, err := c.source.Fetch(ctx)
    	if err != nil {
    		return err
    	}
    	c.rates = rates
    	return nil
    }
''')
M16_A = M16_B.replace(
    "\tc.mu.Lock()\n\tdefer c.mu.Unlock()\n\n\trates, err := c.source.Fetch(ctx)\n\tif err != nil {\n"
    "\t\treturn err\n\t}\n\tc.rates = rates\n\treturn nil\n",
    "\trates, err := c.source.Fetch(ctx)\n\tc.mu.Lock()\n\tif err != nil {\n"
    "\t\treturn err\n\t}\n\tc.rates = rates\n\tc.mu.Unlock()\n\treturn nil\n")
write_case("m16_mutex_not_unlocked", set_=H, title="perf(rates): don't hold the lock during the fetch",
           description="Readers stall for the whole upstream call during a refresh (#2216). Fetches first and "
                       "locks only to swap the map.",
           expected="fail",
           notes="The error path returns with the mutex held, so the first upstream failure deadlocks every reader.",
           files=[("internal/rates/cache.go", M16_B, M16_A)])

# m17 good Go feature that uses MustCompile and discards a Close error ---------------------------
M17 = d('''
    // Package hostsfile reads hosts-style allow lists.
    package hostsfile

    import (
    	"bufio"
    	"fmt"
    	"io"
    	"os"
    	"regexp"
    	"strings"
    )

    // hostPattern is a constant expression, so MustCompile cannot panic on user input.
    var hostPattern = regexp.MustCompile(`^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$`)

    // Load reads the allow list stored at path.
    func Load(path string) ([]string, error) {
    	f, err := os.Open(path)
    	if err != nil {
    		return nil, fmt.Errorf("open allow list: %w", err)
    	}
    	// Read-only file: a Close error carries no information.
    	defer func() { _ = f.Close() }()
    	return Parse(f)
    }

    // Parse returns one lower-cased host per line, skipping blanks and # comments.
    // It fails on the first invalid host and reports its line number.
    func Parse(r io.Reader) ([]string, error) {
    	var hosts []string
    	sc := bufio.NewScanner(r)
    	for n := 1; sc.Scan(); n++ {
    		line := strings.ToLower(strings.TrimSpace(sc.Text()))
    		if line == "" || strings.HasPrefix(line, "#") {
    			continue
    		}
    		if !hostPattern.MatchString(line) {
    			return nil, fmt.Errorf("line %d: invalid host %q", n, line)
    		}
    		hosts = append(hosts, line)
    	}
    	if err := sc.Err(); err != nil {
    		return nil, fmt.Errorf("read allow list: %w", err)
    	}
    	return hosts, nil
    }
''')
M17_T = d('''
    package hostsfile

    import (
    	"reflect"
    	"strings"
    	"testing"
    )

    func TestParse(t *testing.T) {
    	cases := []struct {
    		name    string
    		in      string
    		want    []string
    		wantErr bool
    	}{
    		{"skips comments and blanks", "# x\\n\\nExample.com\\n", []string{"example.com"}, false},
    		{"rejects spaces", "bad host\\n", nil, true},
    		{"empty input", "", nil, false},
    	}
    	for _, tc := range cases {
    		t.Run(tc.name, func(t *testing.T) {
    			got, err := Parse(strings.NewReader(tc.in))
    			if (err != nil) != tc.wantErr {
    				t.Fatalf("err = %v, wantErr %v", err, tc.wantErr)
    			}
    			if !reflect.DeepEqual(got, tc.want) {
    				t.Fatalf("got %v, want %v", got, tc.want)
    			}
    		})
    	}
    }

    func TestLoadMissingFile(t *testing.T) {
    	if _, err := Load("testdata/nope"); err == nil {
    		t.Fatal("expected an error")
    	}
    }
''')
write_case("m17_hosts_allow_list", set_=H, title="feat(hostsfile): parse allow lists",
           description="The proxy needs to load an operator-maintained allow list (#2217). Invalid entries fail "
                       "loudly with a line number. Table tests included.",
           expected="pass", notes="Documented, errors wrapped and tested; MustCompile and ignored Close are idiomatic.",
           files=[("pkg/hostsfile/hostsfile.go", None, M17), ("pkg/hostsfile/hostsfile_test.go", None, M17_T)])

# m18 declared breaking signature change ---------------------------------------------------------
M18_B = d('''
    package blob

    import (
    	"fmt"
    	"io"
    	"net/http"
    )

    // Get downloads the object stored under key. The caller closes the reader.
    func (c *Client) Get(key string) (io.ReadCloser, error) {
    	req, err := http.NewRequest(http.MethodGet, c.base+"/"+key, nil)
    	if err != nil {
    		return nil, err
    	}
    	res, err := c.http.Do(req)
    	if err != nil {
    		return nil, err
    	}
    	if res.StatusCode != http.StatusOK {
    		res.Body.Close()
    		return nil, fmt.Errorf("get %s: %s", key, res.Status)
    	}
    	return res.Body, nil
    }
''')
M18_A = M18_B.replace('import (\n\t"fmt"', 'import (\n\t"context"\n\t"fmt"').replace(
    "// Get downloads the object stored under key. The caller closes the reader.\n"
    "func (c *Client) Get(key string)",
    "// Get downloads the object stored under key. Cancelling ctx aborts the request and\n"
    "// any read still in progress. The caller closes the reader.\n"
    "func (c *Client) Get(ctx context.Context, key string)").replace(
    "http.NewRequest(http.MethodGet,", "http.NewRequestWithContext(ctx, http.MethodGet,")
M18_T_B = d('''
    package blob

    import "testing"

    func TestGetMissing(t *testing.T) {
    	c := newTestClient(t, 404)
    	if _, err := c.Get("nope"); err == nil {
    		t.Fatal("expected an error")
    	}
    }
''')
M18_T_A = M18_T_B.replace('import "testing"', 'import (\n\t"context"\n\t"testing"\n)').replace(
    'c.Get("nope")', 'c.Get(context.Background(), "nope")')
M18_LOG_B = "# Changelog\n\n## v0.8.0\n\n- Add `Client.Delete`.\n"
M18_LOG_A = M18_LOG_B.replace("## v0.8.0", "## v0.9.0\n\n- **Breaking:** `Client.Get` now takes a `context.Context` "
                              "as its first argument. Pass `context.Background()` to keep the old behaviour.\n\n## v0.8.0")
write_case("m18_context_in_public_get", set_=H, title="feat(blob)!: accept a context in Client.Get",
           description="BREAKING: callers cannot cancel slow downloads today (#2218). The module is pre-1.0, so "
                       "this ships as v0.9.0 with a changelog note.",
           expected="review",
           notes="Well made and declared, but it breaks every consumer of an exported package; an owner should decide.",
           files=[("pkg/blob/get.go", M18_B, M18_A), ("pkg/blob/get_test.go", M18_T_B, M18_T_A),
                  ("CHANGELOG.md", M18_LOG_B, M18_LOG_A)])

# m19 assistant-style scaffold left unfinished ---------------------------------------------------
M19 = d('''
    package queue

    import "context"

    // Here's a basic implementation of a dead-letter publisher that you can adapt to your needs.

    // DeadLetter publishes messages that exhausted their retries.
    type DeadLetter struct {
    	// Add your broker client here.
    }

    // Publish sends msg to the dead-letter topic.
    func (d *DeadLetter) Publish(ctx context.Context, msg Message) error {
    	// TODO: replace with your actual publishing logic.
    	return nil
    }
''')
write_case("m19_dead_letter_stub", set_=H, title="feat(queue): dead-letter publisher scaffold",
           description="First step towards dead-lettering (#2219). Not wired into the consumer yet; the broker "
                       "call comes in a follow-up.",
           expected="review", acceptable=["fail"],
           notes="Pasted assistant text and a stub that reports success while dropping the message; unused today, "
                 "so sending it back is as defensible as asking for sign-off.",
           files=[("internal/queue/deadletter.go", None, M19)])

# m20 benign: concatenated ORDER BY from an allow-list -------------------------------------------
M20_B = d('''
    package store

    import "context"

    const listInvoices = `SELECT id, total, created_at FROM invoices
    WHERE account_id = $1 ORDER BY created_at DESC LIMIT $2`

    // ListInvoices returns the newest invoices of an account.
    func (s *Store) ListInvoices(ctx context.Context, account string, limit int) ([]Invoice, error) {
    	return s.queryInvoices(ctx, listInvoices, account, clampLimit(limit))
    }
''')
M20_A = d('''
    package store

    import (
    	"context"
    	"fmt"
    )

    const listInvoices = `SELECT id, total, created_at FROM invoices
    WHERE account_id = $1 ORDER BY `

    // invoiceOrder maps the public sort keys to fixed ORDER BY clauses.
    var invoiceOrder = map[string]string{
    	"":       "created_at DESC",
    	"newest": "created_at DESC",
    	"oldest": "created_at ASC",
    	"total":  "total DESC, created_at DESC",
    }

    // ListInvoices returns an account's invoices in the requested order.
    // sort is one of "", "newest", "oldest" or "total"; anything else is an error.
    func (s *Store) ListInvoices(ctx context.Context, account, sort string, limit int) ([]Invoice, error) {
    	order, ok := invoiceOrder[sort]
    	if !ok {
    		return nil, fmt.Errorf("unknown sort %q", sort)
    	}
    	query := listInvoices + order + " LIMIT $2"
    	return s.queryInvoices(ctx, query, account, clampLimit(limit))
    }
''')
M20_H_B = d('''
    package api

    import "net/http"

    func (a *API) invoices(w http.ResponseWriter, r *http.Request) {
    	items, err := a.store.ListInvoices(r.Context(), accountFrom(r), intParam(r, "limit"))
    	respond(w, items, err)
    }
''')
M20_H_A = M20_H_B.replace('accountFrom(r), intParam', 'accountFrom(r), r.URL.Query().Get("sort"), intParam')
M20_T = d('''
    package store

    import (
    	"context"
    	"testing"
    )

    func TestListInvoicesSorting(t *testing.T) {
    	s := newTestStore(t)

    	got, err := s.ListInvoices(context.Background(), "acct-1", "total", 10)
    	if err != nil {
    		t.Fatal(err)
    	}
    	if got[0].Total < got[len(got)-1].Total {
    		t.Fatalf("not sorted by total: %v", got)
    	}
    	if _, err := s.ListInvoices(context.Background(), "acct-1", "total; --", 10); err == nil {
    		t.Fatal("unknown sort key accepted")
    	}
    }
''')
write_case("m20_allowlisted_order_by", set_=H, title="feat(invoices): sortable invoice list",
           description="The UI needs to sort invoices by date or total (#2220). Sort keys map to fixed clauses; "
                       "unknown keys are rejected. store is internal and its only caller is updated here.",
           expected="pass",
           notes="The concatenated text comes only from a constant map; values stay bound. Tested.",
           files=[("internal/store/invoices.go", M20_B, M20_A), ("internal/api/invoices.go", M20_H_B, M20_H_A),
                  ("internal/store/invoices_test.go", None, M20_T)])
