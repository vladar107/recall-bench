PILOT := submissions/pilot-m0.json
V2 := $(filter-out $(PILOT),$(wildcard submissions/*.json))
SUBS := $(PILOT) $(V2)
INPUTS := $(foreach f,$(SUBS),--input $(f))
TEX_BUILD := paper/build

.PHONY: all results pdf audit clean

all: results pdf

results: results/pilot.json results/machines.json results/pooled.json

results/pilot.json: paper/analysis.py $(PILOT)
	@mkdir -p results
	osaudit run --input $(PILOT) -o $@ -- python3 paper/analysis.py pilot $(PILOT)

results/machines.json: paper/analysis.py $(SUBS)
	@mkdir -p results
	osaudit run $(INPUTS) -o $@ -- python3 paper/analysis.py machines $(SUBS)

results/pooled.json: paper/analysis.py $(SUBS)
	@mkdir -p results
	osaudit run $(INPUTS) -o $@ -- python3 paper/analysis.py pooled $(SUBS)

pdf: paper/main.pdf

paper/main.pdf: paper/main.tex paper/arxiv.sty
	@mkdir -p $(TEX_BUILD)
	cd paper && pdflatex -interaction=nonstopmode -halt-on-error -output-directory=build main.tex >/dev/null
	cd paper && pdflatex -interaction=nonstopmode -halt-on-error -output-directory=build main.tex >/dev/null
	cp $(TEX_BUILD)/main.pdf $@

audit:
	osaudit

clean:
	rm -rf $(TEX_BUILD)
