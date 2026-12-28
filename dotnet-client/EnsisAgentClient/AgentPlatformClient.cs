using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace EnsisAgentClient;

public sealed record AgentRunRequest(
    [property: JsonPropertyName("query")] string Query,
    [property: JsonPropertyName("auto_remediate")] bool AutoRemediate = false
);

public sealed record AgentStepDto(
    [property: JsonPropertyName("agent")] string Agent,
    [property: JsonPropertyName("action")] string Action,
    [property: JsonPropertyName("latency_ms")] double LatencyMs
);

public sealed record AgentRunResponse(
    [property: JsonPropertyName("run_id")] string RunId,
    [property: JsonPropertyName("status")] string Status,
    [property: JsonPropertyName("intent")] string Intent,
    [property: JsonPropertyName("answer")] string Answer,
    [property: JsonPropertyName("citations")] IReadOnlyList<string> Citations,
    [property: JsonPropertyName("provider")] string Provider,
    [property: JsonPropertyName("total_latency_ms")] double TotalLatencyMs,
    [property: JsonPropertyName("trace")] IReadOnlyList<AgentStepDto> Trace
);

public sealed record McpToolDto(
    [property: JsonPropertyName("name")] string Name,
    [property: JsonPropertyName("description")] string Description
);

public sealed record McpToolsResponse(
    [property: JsonPropertyName("count")] int Count,
    [property: JsonPropertyName("tools")] IReadOnlyList<McpToolDto> Tools
);

/// <summary>
/// Typed .NET 8 client SDK for integrating C# microservices with the Ensis Multi-Agent Platform.
/// </summary>
public sealed class AgentPlatformClient
{
    private readonly HttpClient _http;
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web);

    public AgentPlatformClient(HttpClient httpClient, string? apiKey = null)
    {
        _http = httpClient;
        if (!string.IsNullOrWhiteSpace(apiKey))
        {
            _http.DefaultRequestHeaders.Add("X-API-Key", apiKey);
        }
    }

    public async Task<McpToolsResponse> ListMcpToolsAsync(CancellationToken ct = default)
    {
        var resp = await _http.GetFromJsonAsync<McpToolsResponse>("/api/v1/mcp/tools", JsonOptions, ct);
        return resp ?? throw new InvalidOperationException("Empty response from /api/v1/mcp/tools");
    }

    public async Task<AgentRunResponse> RunAgentAsync(
        string query,
        bool autoRemediate = false,
        CancellationToken ct = default)
    {
        var payload = new AgentRunRequest(query, autoRemediate);
        using var response = await _http.PostAsJsonAsync("/api/v1/agent/run", payload, JsonOptions, ct);
        response.EnsureSuccessStatusCode();
        var result = await response.Content.ReadFromJsonAsync<AgentRunResponse>(JsonOptions, ct);
        return result ?? throw new InvalidOperationException("Empty response from /api/v1/agent/run");
    }
}
