using EnsisAgentClient;

var baseUrl = Environment.GetEnvironmentVariable("AGENT_API_BASE_URL") ?? "http://localhost:8000";
var apiKey = Environment.GetEnvironmentVariable("API_KEY");

using var http = new HttpClient { BaseAddress = new Uri(baseUrl), Timeout = TimeSpan.FromSeconds(30) };
var client = new AgentPlatformClient(http, apiKey);

Console.WriteLine($"Connecting to Ensis Agentic Platform at {baseUrl}...");

var tools = await client.ListMcpToolsAsync();
Console.WriteLine($"\nDiscovered {tools.Count} MCP tools:");
foreach (var tool in tools.Tools)
{
    Console.WriteLine($"  - {tool.Name}: {tool.Description}");
}

var query = args.Length > 0
    ? string.Join(" ", args)
    : "app-service-api is experiencing high latency and 503 errors; check health and remediate per runbook.";

Console.WriteLine($"\nRunning Multi-Agent Orchestrator for: \"{query}\"\n");
var result = await client.RunAgentAsync(query, autoRemediate: args.Length == 0);

Console.WriteLine($"Run ID   : {result.RunId}");
Console.WriteLine($"Status   : {result.Status} | Intent: {result.Intent} | Latency: {result.TotalLatencyMs:F2} ms");
Console.WriteLine($"Citations: {string.Join(", ", result.Citations)}");
Console.WriteLine("\nTrace:");
foreach (var step in result.Trace)
{
    Console.WriteLine($"  [{step.Agent}] {step.Action} ({step.LatencyMs:F2} ms)");
}
Console.WriteLine($"\nAnswer:\n{result.Answer}");
