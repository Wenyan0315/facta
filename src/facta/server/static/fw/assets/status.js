const i=e=>e.status==="done"&&e.outcome_evidence==="verified";function n(e){return i(e)?"已验收":e.authorization==="readonly"?"执行结束（只读）":"执行结束（未验收）"}export{n as d,i};
