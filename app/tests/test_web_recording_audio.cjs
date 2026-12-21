const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {RecordingQueue}=require('../../native_ui/web/client_logic.js');
const html=fs.readFileSync(path.join(__dirname,'../../native_ui/web/index.html'),'utf8');
const functions=html.slice(html.indexOf('function applyVolume()'),html.indexOf("$('volume').oninput="));
async function main(){
  let contexts=0,taps=0,resumes=0;
  const handlers={};
  const elements={volume:{value:'1.5'},volumeLabel:{},notice:{},resumeAudio:{hidden:true},
    recordPlayer:{volume:1,addEventListener(name,fn){handlers[name]=fn;}}};
  class AudioContext{
    constructor(){contexts++;this.state='suspended';this.destination={};}
    createMediaElementSource(){taps++;return {connect(){}};}
    createGain(){return {gain:{value:1},connect(){}};}
    resume(){resumes++;this.state='running';return Promise.resolve();}
  }
  const scope=vm.createContext({recContext:null,recGain:null,live:false,gain:null,AudioContext,$:id=>elements[id]});
  vm.runInContext(functions+'\nensureRecordGain();ensureRecordGain();',scope);
  await Promise.resolve();
  assert.equal(contexts,1);assert.equal(taps,1);assert.equal(resumes,1);
  assert.equal(scope.recGain.gain.value,1.5);assert.equal(elements.resumeAudio.hidden,true);
  scope.recContext.state='interrupted';handlers.play();await Promise.resolve();
  assert.equal(resumes,2,'interrupted contexts must resume too');
  scope.recContext.state='suspended';handlers.pointerdown();await Promise.resolve();
  assert.equal(resumes,3,'native controls unlock the existing context in the gesture');
  const order=[],pending=[];
  const player={set src(v){order.push('src');},play(){order.push('play');return new Promise((resolve,reject)=>pending.push({resolve,reject}));}};
  const dom={recordPlayer:player,recordName:{},notice:{textContent:''},autoPlay:{checked:true}};
  const playback=vm.createContext({playbackGeneration:0,recordingActive:false,automatic:true,
    queue:new RecordingQueue(),$:id=>dom[id],stopLive(){},ensureRecordGain(){order.push('prepare');},
    spectrum(){},render(){},queueStatus(){}});
  const play=html.split('\n').find(line=>line.startsWith('function playRecording('));
  vm.runInContext(play,playback);
  vm.runInContext("playRecording({id:'a',name:'a'});playRecording({id:'b',name:'b'});",playback);
  assert.deepEqual(order,['prepare','src','play','prepare','src','play']);
  pending[0].reject(new Error('superseded playback'));await Promise.resolve();
  assert.equal(playback.recordingActive,true);assert.equal(playback.automatic,true);
  pending[1].reject(new Error('real failure'));await Promise.resolve();
  assert.equal(playback.recordingActive,false);assert.equal(playback.automatic,false);
  let pauses=0;player.pause=()=>{pauses++;};
  playback.unlocking=false;
  vm.runInContext(html.split('\n').find(line=>line.startsWith('async function enableAutomatic(')),playback);
  const activation=vm.runInContext('enableAutomatic()',playback);
  vm.runInContext("playRecording({id:'c',name:'c'})",playback);
  pending[2].resolve();
  assert.equal(await activation,false);
  assert.equal(pauses,0,'a superseded silent unlock must not pause the new recording');
  pending[3].resolve();
  console.log('Gesture initialization, interrupted-context recovery and stale-play rejection isolation passed.');
}
main().catch(e=>{console.error(e);process.exitCode=1;});
