{
  description = "etchspec — declarative, code-first laser projects that deterministically produce engraver jobs";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";

    # Pinned knowledge-graph derivation (spec-kit first-class dependency).
    code-review-graph.url =
      "path:/home/max/git/agent-framework/.claude/skills/spec-kit/code-review-graph";
  };

  outputs = { self, nixpkgs, flake-utils, code-review-graph }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs { inherit system; };

        crg = code-review-graph.packages.${system}.code-review-graph;
        crgHook = code-review-graph.lib.${system}.mkShellHook {
          projectName = "etchspec";
          watch = true;
          serveMcp = false; # etchspec ships its own MCP servers; graph MCP not needed
          excludeDirs = [
            "reference"      # python prototype kept for porting, not part of the TS graph
            "dist"
            "build"
            ".astro"
            "test-logs"
          ];
        };
      in
      {
        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            nodejs_22
            pnpm
            uv          # runs the `specify` CLI ephemerally via `uvx`
            git
            python313   # only to run reference/python-prototype while porting to TS
            crg
          ];

          shellHook = crgHook + ''
            export ETCHSPEC_ROOT="$PWD"
            echo "etchspec devshell — node $(node --version 2>/dev/null), pnpm $(pnpm --version 2>/dev/null)"
            echo "specify: run via  uvx --from 'git+https://github.com/github/spec-kit.git@v0.4.1' specify ..."
          '';
        };
      });
}
