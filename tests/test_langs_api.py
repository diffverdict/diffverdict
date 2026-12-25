"""Breaking changes to a public API. For every break there is a change that looks the same and breaks nobody."""
import unittest

from diffverdict.config import load_config
from diffverdict.engine import ReviewEngine
from tests.test_rules_v6 import added, changed, rules
from tests.test_rules_v7_6_state import hunk

DESC = "Adds the change because the issue asked for it."


def sev(diff, rule, title="refactor: tidy up", desc=DESC):
    return [f.severity.value for f in rules(diff, title=title, desc=desc)[1].findings if f.rule == rule]


class Base(unittest.TestCase):
    RULE = "RISK-API-BREAK"

    def quiet(self, path, old, new):
        self.assertEqual(sev(changed(path, old, new), self.RULE), [], (old, new))

    def breaks(self, path, old, new, severity="high"):
        self.assertEqual(sev(changed(path, old, new), self.RULE), [severity], (old, new))


class GoApi(Base):
    def test_breaks(self):
        for old, new in (
            (["func Open(path string) (*DB, error) {"], ["func Open(ctx context.Context, path string) (*DB, error) {"]),
            (["func (c *Client) Headers() map[string]string {"], ["func (c *Client) Headers() map[string][]string {"]),
            (["func (c *Client) Close() {"], ["func (c *Client) Close() error {"]),
            (["func SetUserAsActive(id string) error {", "\treturn nil", "}"], []),
            (["type Option struct {", "\tTimeout int", "}"], ["type Option struct {", "\tDeadline int", "}"]),
            (["const DefaultPort = 80"], ["const defaultPort = 80"]),
            (["type Store interface {", "\tGet(id string) error", "}"],
             ["type Store interface {", "\tGet(ctx context.Context, id string) error", "}"]),
            (["type Option struct {", "\tWait int", "}"], ["type Option struct {", "\tWait time.Duration", "}"]),
        ):
            with self.subTest(old=old):
                self.breaks("client.go", old, new)

    def test_nobody_notices(self):
        for old, new in (
            (["func Open(p string) error {"], ["func Open(path string) error {"]),
            (["func Pair(a string, b string) {"], ["func Pair(a, b string) {"]),
            (["func Log(v interface{}) {"], ["func Log(v any) {"]),
            (["func Get(url string) error {"], ["func Get(url string, opts ...Option) error {"]),
            (["func open(p string) error {"], ["func open(p string, n int) error {"]),
            (["func (c *conn) Read() {"], []),
            (["const DefaultPort = 80"], ["const (", "\tDefaultPort = 80", "\tDefaultHost = \"x\"", ")"]),
            (['func Version() string { return "1.0" }'], ['func Version() string { return "1.1" }']),
            (["func Map[T, U any](xs []T) []U {"], ["func Map[In, Out any](xs []In) []Out {"]),
            (["func Keys(m map[string]any) []string {"], ["func Keys[V any](m map[string]V) []string {"]),
            (["func Walk(fn func(path string) error) {"], ["func Walk(fn func(string) error) {"]),
            (["type User struct {", "\tName string", "}"], ["type User = model.User"]),
            (["func Cut(", "\ts string,", ") {"], ["func Cut(s string) {"]),
        ):
            with self.subTest(old=old):
                self.quiet("client.go", old, new)

    def test_where_it_is(self):
        old, new = ["func Run(a int) {"], ["func Run(a, b int) {"]
        self.breaks("run.go", old, new)
        self.breaks("sdk/run.go", old, new)
        for path in ("pkg/run/run.go", "server/run.go"):            # may well be a program
            self.breaks(path, old, new, "medium")
        for path in ("internal/run/run.go", "cmd/app/run.go", "run_test.go", "examples/run.go"):
            self.quiet(path, old, new)
        self.quiet("main.go", ["package main", *old], ["package main", *new])

    def test_a_parameter_list_that_starts_above_the_hunk(self):
        d = ("diff --git a/a.go b/a.go\n--- a/a.go\n+++ b/a.go\n@@ -9,4 +9,5 @@ func New(\n"
             " \tname string,\n \tport int,\n+\ttoken string,\n ) *Client {\n \treturn nil\n")
        self.assertEqual(sev(d, self.RULE), ["high"])

    def test_moving_a_function_inside_the_package(self):
        body = ["func Open(p string) error {", "\treturn nil", "}"]
        self.assertEqual(sev(changed("a.go", body, []) + added("b.go", "package db", *body), self.RULE), [])

    def test_a_truncated_header_is_not_a_signature(self):
        d = ("diff --git a/a.go b/a.go\n--- a/a.go\n+++ b/a.go\n"
             "@@ -9,3 +9,3 @@ func (b *Broker) AlterUserScramCredentials(req *AlterUserScramCredentialsRe\n"
             " \tx := 1\n-\ty := 2\n+\ty := 3\n \treturn x\n")
        self.assertEqual(sev(d, self.RULE), [])


class ScriptApi(Base):
    def test_breaks(self):
        for path, old, new in (
            ("src/index.ts", ["export { getUser, refresh } from './session';"], ["export { refresh } from './session';"]),
            ("packages/core/src/index.ts", ["export { a as b } from './a';"], ["export { a } from './a';"]),
            ("index.js", ["module.exports = { parse, stringify };"], ["module.exports = { parse };"]),
            ("index.js", ["exports.parse = parse;"], ["exports.parseText = parse;"]),
            ("index.ts", ["export function get(url: string) {"], ["export function get(url: string, key: string) {"]),
            ("index.ts", ["export const get = (url: string, cb?: Cb) => {"], ["export const get = (url: string) => {"]),
            ("index.ts", ["export * from './format';"], []),
            ("index.ts", ["  parse,", "  format,", "  check,", "} from './x';"], ["  parse,", "  check,", "} from './x';"]),
            ("index.ts", ["export function get(id: string): User {"], ["export async function get(id: string): Promise<User> {"]),
        ):
            with self.subTest(old=old):
                self.breaks(path, old, new)

    def test_nobody_notices(self):
        for path, old, new in (
            ("src/index.ts", ["export { getUser } from './session';"], ["export { getUser } from './auth';"]),
            ("src/index.ts", ["export { a, b } from './x';"], ["export {", "  b,", "  a,", "  c,", "} from './x';"]),
            ("src/index.ts", ["export { old } from './x';"], ["export { fresh, fresh as old } from './x';"]),
            ("index.ts", ["export function get(url: string) {"], ["export function get(url: string, retry = 3) {"]),
            ("index.ts", ["export function get(url: string) {"], ["export function get(url: string | URL, o?: O) {"]),
            ("index.ts", ["export function get(url: string) {"], ["export const get = (url: string) => {"]),
            ("src/index.ts", ["export { Button } from './Button';"], ["export * from './Button';"]),
            ("src/index.ts", ["export * from './Button';"], ["export { Button } from './Button';"]),
            ("index.ts", ["export function on(a: string) {"], ["export function on(this: Window, a: string) {"]),
            ("src/components/index.ts", ["export { Old } from './Old';"], []),
            ("src/session.ts", ["export function getUser() {"], []),
        ):
            with self.subTest(old=old, new=new):
                self.quiet(path, old, new)


class TypedApi(Base):
    CS, JAVA = "src/Lib/Client.cs", "src/main/java/lib/Client.java"

    def test_breaks(self):
        doc = ["    /// <summary>Loads one.</summary>"]
        jdoc = ["    /** Loads one. */"]
        for path, old, new in (
            (self.CS, [*doc, "    public User Load(int id)"], [*doc, "    public User Load(int id, bool deep)"]),
            (self.CS, [*doc, "    public User Load(int id)"], [*doc, "    internal User Load(int id)"]),
            (self.CS, [*doc, "    public int Retries { get; set; }"], [*doc, "    public int MaxRetries { get; set; }"]),
            (self.JAVA, [*jdoc, "    public User load(int id) {"], [*jdoc, "    public Optional<User> load(int id) {"]),
            (self.JAVA, [*jdoc, "    public User load(int id) {", "    }"], []),
            (self.JAVA, ["public interface Client {", *jdoc, "    User load(int id);"],
             ["public interface Client {", *jdoc, "    User load(int id, boolean deep);"]),
        ):
            with self.subTest(old=old):
                self.breaks(path, old, new, "medium")

    def test_a_sign_that_others_use_it(self):
        jdoc = ["    /**", "     * Loads one.", "     * @since 2.1", "     */"]
        self.breaks(self.JAVA, [*jdoc, "    public User load(int id) {"], [*jdoc, "    public User load(String id) {"])
        doc = ["    /// <summary>Loads one.</summary>"]
        d = changed(self.CS, [*doc, "    public User Load(int id)"], [*doc, "    public User Load(string id)"])
        listed = changed("src/Lib/PublicAPI.Unshipped.txt", ["Lib.Client.Load(int id) -> User"], ["Lib.Client.Load(string id) -> User"])
        self.assertEqual(sev(d + listed, self.RULE), ["high"])
        config = load_config()
        config["pillars"]["risk"]["public_api"] = ["src/Lib/*"]
        found = [f for f in ReviewEngine(config).review_diff(d, title="refactor: ids", description=DESC).findings
                 if f.rule == self.RULE]
        self.assertEqual([f.severity.value for f in found], ["high"])

    def test_nobody_notices(self):
        doc, jdoc = ["    /// <summary>Loads one.</summary>"], ["    /** Loads one. */"]
        for path, old, new in (
            (self.CS, [*doc, "    public User Load(int id)"], [*doc, "    public User Load(int id, bool deep = false)"]),
            (self.CS, [*doc, "    public User Load(int id)"], [*doc, "    public User? Load(int userId)"]),
            (self.CS, ["    public User Load(int id)"], ["    public User Load(int id, bool deep)"]),       # undocumented
            (self.JAVA, [*jdoc, "    public User load(int id) {"], [*jdoc, "    public User load(final int userId) {"]),
            (self.JAVA, [*jdoc, "    public User load(int id) {"],
             [*jdoc, "    public User load(int id) {", "        return load(id, false);", "    }",
              *jdoc, "    public User load(int id, boolean deep) {"]),
            (self.JAVA, [*jdoc, "    public void close() {"], [*jdoc, "    public boolean close() {"]),
            (self.JAVA, [*jdoc, "    @VisibleForTesting", "    public User load(int id) {"], []),
            (self.JAVA, [*jdoc, "    public <T> T load(T id) {"], [*jdoc, "    public <N> N load(N id) {"]),
            (self.JAVA, ["public class Client {", *jdoc, "    public User load(int id) {"], ["public class Client extends Base {"]),
            ("src/main/java/app/OrderService.java", [*jdoc, "    public User load(int id) {"], []),
            ("src/main/java/app/UserController.java", [*jdoc, "    public User load(int id) {"], []),
        ):
            with self.subTest(old=old, new=new):
                self.quiet(path, old, new)


class Declared(Base):
    D = changed("client.go", ["func Open(p string) {"], ["func Open(p string, n int) {"])

    def test_the_author_says_so(self):
        for title, desc in (("feat!: open takes a size", DESC), ("Open takes a size", "BREAKING CHANGE: pass a size.")):
            self.assertEqual(sev(self.D, self.RULE, title, desc), ["info"])

    def test_other_things_break_too(self):
        for title, desc in (("fix: unbreaking CI", DESC), ("fix: imports", "Fixes the build-breaking import cycle.")):
            self.assertEqual(sev(self.D, self.RULE, title, desc), ["high"])

    def test_a_denial_is_not_a_declaration(self):
        for desc in ("No breaking changes in this one.", "This is not a breaking change.", "A non-breaking cleanup."):
            self.assertEqual(sev(self.D, self.RULE, desc=desc), ["high"], desc)

    def test_removing_what_was_deprecated(self):
        d = changed("client.go", ["// Deprecated: use Load.", "func Open(p string) {", "}"], [])
        self.assertEqual(sev(d, self.RULE), ["medium"])


class JsonField(Base):
    RULE = "RISK-API-FIELD"
    DTO = "src/Shop/Contracts/OrderResponse.cs"

    def test_breaks(self):
        for path, lines in (
            ("api/order.go", [" type OrderResponse struct {", '-\tTotal int `json:"total"`', '+\tTotal int `json:"amount"`', " }"]),
            (self.DTO, [" public class OrderResponse", " {", "-    public int Total { get; set; }",
                        "+    public int Amount { get; set; }", " }"]),
            (self.DTO, ["-public record OrderResponse(Guid Id, decimal Total);", "+public record OrderResponse(Guid Id, decimal Amount);"]),
            ("src/main/java/shop/api/OrderDto.java", [" public class OrderDto {", '-    @JsonProperty("total")',
                                                      '+    @JsonProperty("amount")', "     private int total;", " }"]),
            ("src/routes/orders.ts", [" res.json({", "   id: order.id,", "-  total: order.total,", "+  amount: order.total,", " });"]),
        ):
            with self.subTest(path=path, lines=lines):
                self.assertEqual(sev(hunk(path, *lines), self.RULE), ["high"])

    def test_who_reads_it(self):
        lines = [" res.json({", "   id: order.id,", "-  total: order.total,", "+  amount: order.total,", " });"]
        page = changed("web/src/Order.tsx", ["  <b>{order.total}</b>"], ["  <b>{order.amount}</b>"])
        self.assertEqual(sev(hunk("src/routes/orders.ts", *lines) + page, self.RULE), ["medium"])    # ships together
        dto = [" public class StockRequest {", "-    private int count;", "+    private int amount;", " }"]
        self.assertEqual(sev(hunk("src/main/java/shop/client/dto/StockRequest.java", *dto), self.RULE), ["medium"])  # ours to send

    def test_only_the_case_changes(self):
        d = hunk("api/user.go", " type UserResponse struct {", '-\tID int `json:"userId"`', '+\tID int `json:"userID"`', " }")
        self.assertEqual(sev(d, self.RULE), ["high"])

    def test_the_name_stays_on_the_wire(self):
        for path, lines in (
            (self.DTO, [" public class OrderResponse", " {", "-    public int Total { get; set; }",
                        '+    [JsonPropertyName("total")]', "+    public int Amount { get; set; }", " }"]),
            ("src/main/java/shop/api/OrderDto.java", [" public class OrderDto {", "-    private int total;",
                                                      '+    @JsonProperty("total")', "+    private int amount;", " }"]),
            ("api/order.go", [" type OrderResponse struct {", '-\tTotal int `json:"total"`', '+\tAmount int64 `json:"total"`', " }"]),
            (self.DTO, [" public class OrderResponse", " {", "     public int Total { get; set; }", "+    public int Tax { get; set; }", " }"]),
            ("src/main/java/shop/api/OrderDto.java", [" public class OrderDto {", "-    private int total;",
                                                      "+    private final int total;", " }"]),
            ("src/routes/orders.ts", ["-res.json({ id, total });", "+res.json({ ...base, total });"]),
            ("src/routes/orders.ts", ["-res.json({ id, total });", "+res.json(serialize(order));"]),
            (self.DTO, [" public class OrderResponse", " {", "-    public string Full { get; set; }",
                        "+    public string Full => First;", " }"]),
            ("src/Shop/Events/OrderEvent.cs", ["-public record OrderEvent(int Total) : INotification;",
                                               "+public record OrderEvent(int Amount) : INotification;"]),
            ("src/routes/orders.ts", [" res.json({", "-  total,", "+  total: sum(order),", " });"]),
            ("src/Shop/Services/Cart.cs", [" public class Cart", " {", "-    public int Total { get; set; }",
                                           "+    public int Amount { get; set; }", " }"]),
        ):
            with self.subTest(path=path, lines=lines):
                self.assertEqual(sev(hunk(path, *lines), self.RULE), [])

    def test_requests(self):
        path = "src/main/java/shop/api/OrderRequest.java"
        head = [" public class OrderRequest {", "     private String sku;"]
        self.assertEqual(sev(hunk(path, *head, "+    @NotNull", "+    private String region;", " }"), self.RULE), ["high"])
        self.assertEqual(sev(hunk(path, *head, "+    private String region;", " }"), self.RULE), [])
        self.assertEqual(sev(hunk(path, head[0], "+    @NotBlank", head[1], " }"), self.RULE), ["high"])
        self.assertEqual(sev(hunk(path, *head, "-    private String note;", " }"), self.RULE), [])      # ignored if sent
        self.assertEqual(sev(added(path, "public class OrderRequest {", "    @NotNull", "    private String sku;", "}"),
                             self.RULE), [])

    def test_a_retired_type(self):
        d = hunk("api/order.go", "-type OldResponse struct {", '-\tTotal int `json:"total"`', "-}", " ")
        self.assertEqual(sev(d, self.RULE), [])


class Routes(Base):
    RULE = "RISK-API-ROUTE"

    def test_breaks(self):
        self.breaks("src/app.js", ["app.get('/orders/:id/items', items);"], ["app.get('/orders/:id/lines', items);"])
        self.breaks("src/main/java/shop/OrderController.java", ['    @GetMapping("/items")'], ['    @GetMapping("/lines")'])
        self.breaks("server/routes.go", ['\tr.GET("/orders/items", h.Items)'], ['\tr.GET("/orders/lines", h.Items)'])

        self.breaks("server/routes.go", ['\tr.GET("/logout", h.Out)'], ['\tr.POST("/logout", h.Out)'])
        self.breaks("src/app.js", ["app.get('/users/:id', one);"], ["app.get('/teams/:id', one);"])

    def test_a_deleted_route_file(self):
        gone = ("diff --git a/src/users.js b/src/users.js\ndeleted file mode 100644\n--- a/src/users.js\n+++ /dev/null\n"
                "@@ -1 +0,0 @@\n-router.get('/users', list);\n")
        self.assertEqual(sev(gone + changed("src/app.js", ["app.use(users);"], ["app.use(teams);"]), self.RULE), ["high"])

    def test_nobody_notices(self):
        self.quiet("src/app.js", ["app.get('/health', health);"], ["app.get(", "  '/health',", "  health,", ");"])
        self.quiet("src/app.js", ["app.get('/health', health);"], ["app.get(PATHS.health, health);"])
        self.quiet("src/app.js", ["app.get('/books', list);"], ["router.route('/books').get(list);"])
        self.quiet("server/routes.go", ['\tmux.HandleFunc("/users", list)'], ['\tmux.HandleFunc("GET /users", list)'])
        self.quiet("server/routes.go", ['\tr.GET("/api/users", list)'],
                   ['\tusers := r.Group("/api/users")', '\tusers.GET("", list)'])
        self.quiet("client/client.go", ['\tc.api.Get("/v1/ping", nil)'], ['\tc.api.Get("/v1/pong", nil)'])
        self.quiet("src/main/java/shop/OrderController.java", ['    @GetMapping("/items")'],
                   ['    @GetMapping(', '        produces = JSON, value = "/items")'])
        self.quiet("src/app.js", ["app.get('/orders/:id', one);"], ["app.get('/orders/:orderId', auth, one);"])
        self.quiet("src/app.js", ["app.get('/v1/orders', list);"], ["router.get('/orders', list);"])
        self.quiet("src/main/java/shop/OrderController.java", ['    @RequestMapping(value = "/items")'],
                   ['    @GetMapping("/items")'])
        self.quiet("web/src/api.ts", ["  return api.get('/orders', opts);"], ["  return api.get('/invoices', opts);"])


if __name__ == "__main__":
    unittest.main()
