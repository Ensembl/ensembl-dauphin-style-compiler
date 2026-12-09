{
  description = "memcached for the genome browser, as a Nix-built OCI image";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs }:
    let
      systems = [ "aarch64-darwin" "x86_64-darwin" "aarch64-linux" "x86_64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});

      start = pkgs: pkgs.writeScript "memcached-start" ''
        #!${pkgs.dash}/bin/dash
        exec ${pkgs.memcached}/bin/memcached -m "''${MEMCACHED_MB:-4096}" -p 11211 -l 0.0.0.0 "$@"
      '';
    in {
      packages = forAll (pkgs: {
        memcached = pkgs.memcached;
        default = pkgs.memcached;
      } // pkgs.lib.optionalAttrs pkgs.stdenv.isLinux {
        image = pkgs.dockerTools.buildLayeredImage {
          name = "memcached";
          tag = "nix";
          contents = [ pkgs.dockerTools.fakeNss ];
          config = {
            Cmd = [ "${start pkgs}" ];
            User = "65534:65534";
            ExposedPorts."11211/tcp" = { };
          };
        };
      });

      apps = forAll (pkgs: {
        default = {
          type = "app";
          program = "${pkgs.writeShellScript "memcached-demo" ''
            echo "memcached from ${pkgs.memcached}"
            exec ${pkgs.memcached}/bin/memcached -m "''${MEMCACHED_MB:-64}" -p 11211 -l 127.0.0.1 -vv "$@"
          ''}";
        };
      });
    };
}
