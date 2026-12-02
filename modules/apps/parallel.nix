{ pkgs, ... }:
let
  wrappedParallel = pkgs.symlinkJoin {
    name = "parallel";
    paths = [ pkgs.parallel ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      wrapProgram "$out/bin/parallel" --add-flags "--will-cite"
      # `sem` is Ataraxy-Labs/sem (mise.nix); `parallel --semaphore` still works.
      rm "$out/bin/sem"
    '';
    meta.mainProgram = "parallel";
  };
in
{
  parallel = {
    enable = true;
    package = wrappedParallel;
  };
}
